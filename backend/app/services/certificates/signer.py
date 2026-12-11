"""Restricted local signer service. No TCP listener; root key is never accepted.

Deployment installs this under a separate service account with a private issuer
and read-only policy. The Web account receives only the local IPC authentication
key/address. CLI startup is explicit; nothing is installed by importing this file.
"""

import argparse
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client
from pathlib import Path

from . import pki
from . import protocol as wire
from .local_ipc import listener as local_listener


class Signer:
    def __init__(self, policy, journal, *, clock=pki.utcnow):
        self.policy, self.journal, self.clock = policy, Path(journal), clock
        with closing(sqlite3.connect(self.journal)) as db:
            existing = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            pki.require(
                not existing
                or db.execute("PRAGMA application_id").fetchone()[0] == 0x58435331,
                "invalid signer journal",
            )
            db.execute("PRAGMA application_id=0x58435331")
            db.executescript("""CREATE TABLE IF NOT EXISTS issued(
                rotation TEXT PRIMARY KEY, digest TEXT NOT NULL, slot TEXT NOT NULL,
                generation INTEGER NOT NULL, certificate TEXT NOT NULL, chain TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS slot_generation ON issued(slot,generation);""")

    def sign(self, request):
        pki.require(
            set(request)
            == {
                "deployment_id",
                "slot_id",
                "rotation_id",
                "candidate_generation",
                "trust_generation",
                "csr_pem",
            }
        )
        slot_id, generation = request["slot_id"], request["candidate_generation"]
        pki.require(request["deployment_id"] == self.policy["deployment_id"])
        slot = self.policy["slots"].get(slot_id)
        pki.require(slot is not None, "signer slot not enrolled")
        pki.require(request["trust_generation"] == slot["trust_generation"])
        pki.require(type(generation) is int and generation > slot["initial_generation"])
        digest = hashlib.sha256(wire.canonical(request)).hexdigest()
        with closing(sqlite3.connect(self.journal, timeout=3)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT digest,certificate,chain FROM issued WHERE rotation=?",
                (request["rotation_id"],),
            ).fetchone()
            if prior:
                pki.require(prior[0] == digest, "signer rotation conflict")
                return dict(certificate_pem=prior[1], issuer_chain_pem=prior[2])
            latest = db.execute(
                "SELECT max(generation) FROM issued WHERE slot=?", (slot_id,)
            ).fetchone()[0]
            pki.require(
                latest is None or generation > latest, "signer generation conflict"
            )
            # Paths are enrolled by the installer, never supplied by the request.
            issuer = self.policy["issuers"][slot["issuer"]]
            certificate = pki.issue(
                request["csr_pem"],
                slot["policy"],
                Path(issuer["certificate_file"]).read_text("ascii"),
                Path(issuer["key_file"]).read_text("ascii"),
                now=self.clock(),
            )
            chain = Path(issuer["chain_file"]).read_text("ascii")
            pki.validate(
                certificate,
                chain,
                Path(issuer["root_file"]).read_text("ascii"),
                slot["policy"],
                csr_pem=request["csr_pem"],
                now=self.clock(),
                renewal=True,
            )
            db.execute(
                "INSERT INTO issued VALUES(?,?,?,?,?,?)",
                (
                    request["rotation_id"],
                    digest,
                    slot_id,
                    generation,
                    certificate,
                    chain,
                ),
            )
            return dict(certificate_pem=certificate, issuer_chain_pem=chain)


class LocalSigner:
    def __init__(self, address, auth_file):
        self.address, self.auth_file = address, Path(auth_file)
        if os.name == "nt":
            pki.require(address.startswith("\\\\.\\pipe\\ai-eval-cert-"))
        else:
            pki.require(Path(address).is_absolute())

    def sign(self, request):
        family = "AF_PIPE" if os.name == "nt" else "AF_UNIX"
        try:
            with Client(
                self.address, family=family, authkey=self.auth_file.read_bytes()
            ) as conn:
                conn.send_bytes(wire.canonical(request))
                pki.require(conn.poll(10), "local signer unavailable")
                reply = wire.loads(conn.recv_bytes(wire.MAX_BYTES))
        except (AuthenticationError, EOFError, OSError):
            raise pki.CertificateError("local signer unavailable") from None
        pki.require(reply.get("ok") is True, "local signer rejected renewal")
        return reply["result"]


def serve(policy_file, address, auth_file, journal):
    # These files must be installed with service-account DACLs. The helper never
    # loads a root private key and is not exposed as an HTTP management server.
    policy = json.loads(Path(policy_file).read_text("utf-8"))
    LocalSigner(address, auth_file)  # Reject any TCP/network address.
    signer = Signer(policy, journal)
    with local_listener(
        address, Path(auth_file).read_bytes(), policy.get("allowed_sids", [])
    ) as listener:
        while True:
            try:
                conn = listener.accept()
            except (AuthenticationError, EOFError, OSError):
                continue
            with conn:
                try:
                    if not conn.poll(5):
                        continue
                    result = signer.sign(wire.loads(conn.recv_bytes(wire.MAX_BYTES)))
                    reply = {"ok": True, "result": result}
                except (ValueError, KeyError, OSError, sqlite3.Error):
                    reply = {"ok": False, "code": "renewal_rejected"}
                try:
                    conn.send_bytes(wire.canonical(reply))
                except (OSError, EOFError):
                    pass  # Signed certificate remains durably retrievable by same ID.


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("policy", "address", "auth-file", "journal"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    serve(args.policy, args.address, args.auth_file, args.journal)
