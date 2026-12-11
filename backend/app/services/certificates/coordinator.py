"""Durable certificate orchestration. All writes use the same saved rotation ID.

No method in this module dispatches an evaluation, creates a session, stops a
service, modifies an authority, or widens an enrolled scope.
"""

import sqlite3
from datetime import datetime, timedelta
from uuid import uuid4

from filelock import FileLock

from . import pki
from . import protocol as wire
from .transport import Uncertain


class Pending(RuntimeError):
    pass


class Coordinator:
    def __init__(self, store, transport, signer):
        self.store, self.transport, self.signer = store, transport, signer

    def _request(self, e, method, path, body=None, **kwargs):
        status, value = self.transport.request(method, path, body, **kwargs)
        wire.checked(value)
        if value["kind"] == "problem":
            if status == 404 and value["code"] == "not_found":
                return None
            if status == 503 and value["code"] in ("not_ready", "storage_error"):
                raise Pending("peer recovering; query same rotation later")
            raise pki.CertificateError(
                "certificate peer rejected operation: " + value["code"]
            )
        pki.require(status in (200, 201, 202), "unexpected management HTTP status")
        if status == 202:
            pki.require(
                value["kind"] == "rotation"
                and value["state"] in ("committing", "recovering")
            )
        pki.require(
            value["deployment_id"] == e["policy"]["deployment_id"],
            "deployment identity mismatch",
        )
        return value

    def _rotation(self, e, job, value):
        wire.checked(value, "rotation")
        pki.require(
            (
                value["rotation_id"],
                value["slot_id"],
                value["expected_generation"],
                value["trust_generation"],
            )
            == (job["id"], e["policy"]["slot_id"], job["expected"], job["trust"])
        )
        material = job["material"]
        if material.get("candidate") is not None:
            pki.require(value["candidate_generation"] == material["candidate"])
        if material.get("csr") is not None:
            pki.require(value["csr_pem"] == material["csr"])
        if material.get("cert") and value["candidate_fingerprint"]:
            pki.require(
                value["candidate_fingerprint"]
                == pki.fingerprint(pki.certs(material["cert"])[0])
            )
        pki.require(
            value["state"] not in ("aborted", "revoked"),
            "rotation aborted or revoked; no automatic resurrection",
        )
        return value

    def _save(self, job, phase, **fields):
        self.store.save_job(job["id"], phase, {**job["material"], **fields})
        return self.store.job(job["id"])

    def advance(self, ident):
        e = self.store.enrollment(ident)
        pki.require(e["state"] == "active")
        with self.store.tx() as db:
            generation = db.execute(
                "SELECT state FROM generations WHERE enrollment=? AND generation=?",
                (ident, e["active"]),
            ).fetchone()
            pki.require(
                generation is not None and generation["state"] == "active",
                "active generation revoked",
            )
            pending = db.execute(
                "SELECT id FROM rotations WHERE enrollment=? AND phase NOT IN ('done','aborted')",
                (ident,),
            ).fetchone()
        if pending:
            job = self.store.job(pending["id"])
        else:
            status = self._request(e, "GET", "/status")
            wire.checked(status, "status")
            slots = [
                x for x in status["slots"] if x["slot_id"] == e["policy"]["slot_id"]
            ]
            pki.require(len(slots) == 1)
            slot = slots[0]
            pki.require(
                (
                    slot["role"],
                    slot["scope"],
                    slot["generation"],
                    slot["trust_generation"],
                )
                == (e["policy"]["role"], e["scope"], e["active"], e["trust"]),
                "peer enrollment diverged",
            )
            pki.require(not slot["authorization_revoked"], "peer authorization revoked")
            current = self.store.current(ident)
            pki.require(slot["fingerprint"] == current["public"]["fingerprint"])
            job = self.store.begin(ident, "renew-" + uuid4().hex)
        path = "/rotations/" + job["id"]
        base = dict(rotation_id=job["id"])

        def msg(kind, **kw):
            return wire.message(kind, e["policy"]["deployment_id"], **base, **kw)

        def query():
            value = self._request(e, "GET", path)
            return self._rotation(e, job, value) if value is not None else None

        if job["phase"] == "local_prepared":
            peer = query()
            if peer is None:
                peer = self._request(
                    e,
                    "POST",
                    "/rotations",
                    msg(
                        "prepare",
                        slot_id=e["policy"]["slot_id"],
                        expected_generation=job["expected"],
                        expected_trust_generation=job["trust"],
                        csr_pem=job["material"]["csr"],
                    ),
                )
                self._rotation(e, job, peer)
            pki.require(peer["state"] == "prepared")
            pki.csr(peer["csr_pem"], e["policy"])
            job = self._save(
                job,
                "peer_prepared",
                csr=peer["csr_pem"],
                candidate=peer["candidate_generation"],
            )
        if job["phase"] == "peer_prepared":
            signed = self.signer.sign(
                dict(
                    deployment_id=e["policy"]["deployment_id"],
                    slot_id=e["policy"]["slot_id"],
                    rotation_id=job["id"],
                    candidate_generation=job["material"]["candidate"],
                    trust_generation=job["trust"],
                    csr_pem=job["material"]["csr"],
                )
            )
            pki.validate(
                signed["certificate_pem"],
                signed["issuer_chain_pem"],
                job["material"]["issuer_trust"],
                e["policy"],
                private_pem=job["material"]["key"],
                csr_pem=job["material"]["csr"],
                now=self.store.clock(),
                renewal=True,
            )
            job = self._save(
                job,
                "signed",
                cert=signed["certificate_pem"],
                issuer_chain=signed["issuer_chain_pem"],
            )
        if job["phase"] == "signed":
            job = self._save(
                job, "commit_sent"
            )  # Intent precedes possible peer effect.
        if job["phase"] == "commit_sent":
            peer = query()
            pki.require(peer is not None, "prepared rotation disappeared")
            if peer["state"] == "prepared":
                peer = self._request(
                    e,
                    "POST",
                    path + "/commit",
                    msg(
                        "commit",
                        expected_generation=job["expected"],
                        expected_trust_generation=job["trust"],
                        certificate_pem=job["material"]["cert"],
                        issuer_chain_pem=job["material"]["issuer_chain"],
                    ),
                )
                self._rotation(e, job, peer)
            if peer["state"] in ("committing", "recovering"):
                return "pending"
            pki.require(peer["state"] in ("committed", "confirmed", "retired"))
            old_expiry = datetime.fromisoformat(self.store.public(ident)["expires_at"])
            overlap = datetime.fromisoformat(peer["overlap_until"])
            pki.require(
                overlap <= old_expiry
                and overlap <= self.store.clock() + timedelta(days=7),
                "overlap exceeds policy",
            )
            job = self._save(job, "peer_active", overlap_until=peer["overlap_until"])
        if job["phase"] == "peer_active":
            # For server this proves the actual new acceptor context, not its global
            # advertised status. For clients it proves possession of the candidate.
            material = job["material"]
            proof = self._request(
                e,
                "GET",
                path + "/proof",
                material=None if e["policy"]["role"] == "server" else material,
                expected_server=pki.fingerprint(pki.certs(material["cert"])[0])
                if e["policy"]["role"] == "server"
                else None,
            )
            wire.checked(proof, "proof")
            pki.require(
                (
                    proof["rotation_id"],
                    proof["slot_id"],
                    proof["candidate_generation"],
                    proof["candidate_fingerprint"],
                )
                == (
                    job["id"],
                    e["policy"]["slot_id"],
                    material["candidate"],
                    pki.fingerprint(pki.certs(material["cert"])[0]),
                )
            )
            job = self._save(job, "proven", proof_token=proof["proof_token"])
        if job["phase"] == "proven":
            peer = query()
            if peer["state"] == "committed":
                peer = self._request(
                    e,
                    "POST",
                    path + "/confirm",
                    msg("confirm", proof_token=job["material"]["proof_token"]),
                )
                self._rotation(e, job, peer)
            pki.require(peer["state"] in ("confirmed", "retired"))
            job = self._save(job, "confirmed")
        if job["phase"] == "confirmed":
            material = {
                k: job["material"][k]
                for k in ("cert", "key", "ca", "issuer_chain", "issuer_trust")
            }
            self.store.activate(job["id"], job["material"]["candidate"], material)
            job = self.store.job(job["id"])
        if job["phase"] == "local_active":
            peer = query()
            if peer["state"] == "confirmed":
                peer = self._request(e, "POST", path + "/retire", msg("retire"))
                self._rotation(e, job, peer)
            pki.require(peer["state"] == "retired")
            job = self._save(job, "retired")
        if job["phase"] == "retired":
            self.store.complete(job["id"])
        return "done"

    def tick(self, deployment_id=None):
        """One process-local pass; durable lock also excludes duplicate schedulers."""
        with FileLock(str(self.store.path) + ".renew.lock", timeout=0):
            due = [self.store.enrollment(x) for x in self.store.due()]
            if deployment_id is not None:
                due = [e for e in due if e["policy"]["deployment_id"] == deployment_id]
            order = {"maintenance": 0, "server": 1, "model": 2, "business": 3}
            due.sort(key=lambda e: (order[e["policy"]["role"]], e["id"]))
            stopped, result = set(), {}
            for e in due:
                deployment = e["policy"]["deployment_id"]
                if deployment in stopped:
                    continue
                # Persisted dependency failure/backoff also blocks lower-priority
                # rotations on a later pass, not only within this one Python loop.
                dependencies = [
                    d
                    for d in self.store.list_enrollments()
                    if d["policy"]["deployment_id"] == deployment
                    and d["policy"]["role"] in ("maintenance", "server")
                    and order[d["policy"]["role"]] < order[e["policy"]["role"]]
                ]
                blocked = False
                for dependency in dependencies:
                    with self.store.tx() as db:
                        pending = db.execute(
                            "SELECT 1 FROM rotations WHERE enrollment=? AND phase NOT IN ('done','aborted')",
                            (dependency["id"],),
                        ).fetchone()
                    if (
                        dependency["state"] != "active"
                        or dependency["error"]
                        or pending
                    ):
                        blocked = True
                if blocked:
                    continue
                try:
                    state = self.advance(e["id"])
                    result[e["id"]] = state
                    if state == "pending":
                        self.store.waiting(e["id"])
                        stopped.add(deployment)
                except (
                    Pending,
                    Uncertain,
                    pki.CertificateError,
                    OSError,
                    sqlite3.Error,
                ):
                    self.store.failed(e["id"], "renewal_failed")
                    stopped.add(deployment)
                    result[e["id"]] = "needs_attention"
            return result
