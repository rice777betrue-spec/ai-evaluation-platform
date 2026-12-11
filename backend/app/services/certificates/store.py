"""Encrypted append-only generations + crash-safe rotation journal, separate from eval DB.

The platform row receives a fail-closed enrollment reference once, not a changing key.
No historic evaluation row or binding stamp is rewritten by rotation.
"""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from . import pki

APPLICATION_ID = 0x58434331
SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS enrollments(
 id TEXT PRIMARY KEY, project TEXT NOT NULL, scope TEXT NOT NULL, policy TEXT NOT NULL,
 anchor TEXT NOT NULL, state TEXT NOT NULL, active INTEGER NOT NULL, trust INTEGER NOT NULL,
 next_check TEXT, last_success TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS generations(
 enrollment TEXT NOT NULL, generation INTEGER NOT NULL, trust INTEGER NOT NULL,
 public TEXT NOT NULL, encrypted TEXT, state TEXT NOT NULL, rotation TEXT,
 PRIMARY KEY(enrollment,generation), FOREIGN KEY(enrollment) REFERENCES enrollments(id));
CREATE UNIQUE INDEX IF NOT EXISTS generation_pin ON generations(json_extract(public,'$.fingerprint'));
CREATE TABLE IF NOT EXISTS rotations(
 id TEXT PRIMARY KEY, enrollment TEXT NOT NULL, phase TEXT NOT NULL, expected INTEGER NOT NULL,
 trust INTEGER NOT NULL, encrypted TEXT NOT NULL, updated TEXT NOT NULL,
 FOREIGN KEY(enrollment) REFERENCES enrollments(id));
CREATE UNIQUE INDEX IF NOT EXISTS one_rotation ON rotations(enrollment)
 WHERE phase NOT IN ('done','aborted');
CREATE TABLE IF NOT EXISTS audit(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, enrollment TEXT NOT NULL, rotation TEXT,
 event TEXT NOT NULL, at TEXT NOT NULL, detail TEXT NOT NULL);
"""


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


class Store:
    def __init__(self, path, protect, unprotect, *, clock=pki.utcnow, create=False):
        self.path, self.protect, self.unprotect, self.clock = (
            Path(path),
            protect,
            unprotect,
            clock,
        )
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with closing(sqlite3.connect(self.path)) as db:
                tables = db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
                app_id = db.execute("PRAGMA application_id").fetchone()[0]
                pki.require(
                    not tables
                    or (
                        app_id == APPLICATION_ID
                        and db.execute("PRAGMA user_version").fetchone()[0]
                        == SCHEMA_VERSION
                    ),
                    "not a credential lifecycle database",
                )
                db.executescript(DDL)
                db.execute(f"PRAGMA application_id={APPLICATION_ID}")
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    @contextmanager
    def tx(self, *, write=False):
        # Never silently recreate a lost enrolled vault during lookup.
        if not self.path.parent.exists():
            raise pki.CertificateError("managed credential store unavailable")
        if not self.path.is_file():
            raise pki.CertificateError("managed credential store unavailable")
        with closing(
            sqlite3.connect(
                self.path.resolve().as_uri() + "?mode=rw", uri=True, timeout=3
            )
        ) as db:
            db.row_factory = sqlite3.Row
            pki.require(
                db.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID
                and db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION,
                "invalid credential store identity",
            )
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    def _event(self, db, enrollment, rotation, event, detail=None):
        db.execute(
            "INSERT INTO audit(enrollment,rotation,event,at,detail) VALUES(?,?,?,?,?)",
            (
                enrollment,
                rotation,
                event,
                self.clock().isoformat(),
                encode(detail or {}),
            ),
        )

    def material_public(self, material, policy, *, csr=None, renewal=False):
        out = pki.validate(
            material["cert"],
            material["issuer_chain"],
            material["issuer_trust"],
            policy,
            private_pem=material.get("key"),
            csr_pem=csr,
            now=self.clock(),
            renewal=renewal,
        )
        roots = pki.trust_roots(material["ca"], now=self.clock())
        for root in roots:
            pki.valid_time(root, self.clock())
        out["ca_digest"] = hashlib.sha256(material["ca"].encode()).hexdigest()
        out["chain_expires_at"] = min(
            datetime.fromisoformat(out["chain_expires_at"]),
            *(r.not_valid_after_utc for r in roots),
        ).isoformat()
        return out

    def enroll(
        self, ident, project, scope, policy, material, anchor, *, generation=1, trust=1
    ):
        if policy["role"] in ("model", "business"):
            pki.require(
                scope
                and scope["project_id"] == project
                and scope["mode"] == policy["role"]
            )
            pki.require(
                set(scope)
                == {"project_id", "target_id", "binding_id", "mode", "environment"}
            )
        else:
            pki.require(policy["role"] in ("server", "maintenance") and scope is None)
        pki.require(
            type(generation) is int
            and generation >= 1
            and type(trust) is int
            and trust >= 1
        )
        public = self.material_public(material, policy)
        anchor = anchor or dict(
            identity=public["fingerprint"], ca_digest=public["ca_digest"]
        )
        # During the one-time approved root migration the stamp keeps the original
        # legacy anchor. The signed enrollment binds that anchor to the new PKI.
        with self.tx(write=True) as db:
            pki.require(
                db.execute("SELECT 1 FROM enrollments WHERE id=?", (ident,)).fetchone()
                is None,
                "already enrolled",
            )
            db.execute(
                "INSERT INTO enrollments VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ident,
                    project,
                    encode(scope),
                    encode(policy),
                    encode(anchor),
                    "installing",
                    generation,
                    trust,
                    None,
                    None,
                    None,
                ),
            )
            db.execute(
                "INSERT INTO generations VALUES(?,?,?,?,?,?,NULL)",
                (
                    ident,
                    generation,
                    trust,
                    encode(public),
                    self.protect(project, material),
                    "active",
                ),
            )
            self._event(db, ident, None, "enrollment_prepared")

    def activate_enrollment(self, ident):
        with self.tx(write=True) as db:
            row = db.execute(
                "SELECT state FROM enrollments WHERE id=?", (ident,)
            ).fetchone()
            pki.require(row and row["state"] == "installing")
            db.execute(
                "UPDATE enrollments SET state='active',next_check=? WHERE id=?",
                (self.clock().isoformat(), ident),
            )
            self._event(db, ident, None, "enrollment_activated")

    def enrollment(self, ident):
        with self.tx() as db:
            row = db.execute(
                "SELECT * FROM enrollments WHERE id=?", (ident,)
            ).fetchone()
        pki.require(row is not None, "managed enrollment missing")
        out = dict(row)
        for name in ("scope", "policy", "anchor"):
            out[name] = json.loads(out[name])
        return out

    def current(self, ident):
        with self.tx() as db:
            row = db.execute(
                "SELECT e.project,e.scope,e.policy,e.anchor,e.state AS authorization,g.* "
                "FROM enrollments e JOIN generations g ON g.enrollment=e.id AND g.generation=e.active "
                "WHERE e.id=?",
                (ident,),
            ).fetchone()
        pki.require(
            row is not None
            and row["authorization"] == "active"
            and row["state"] == "active",
            "managed credential disabled",
        )
        result = dict(row)
        for key in ("scope", "policy", "anchor", "public"):
            result[key] = json.loads(result[key])
        pki.require(
            self.clock() < datetime.fromisoformat(result["public"]["chain_expires_at"]),
            "managed credential expired",
        )
        result["material"] = self.unprotect(result["project"], result.pop("encrypted"))
        checked = self.material_public(result["material"], result["policy"])
        pki.require(checked == result["public"], "managed credential integrity failed")
        return result

    def public(self, ident):
        e = self.enrollment(ident)
        with self.tx() as db:
            g = db.execute(
                "SELECT public,state FROM generations WHERE enrollment=? AND generation=?",
                (ident, e["active"]),
            ).fetchone()
            pending = db.execute(
                "SELECT 1 FROM rotations WHERE enrollment=? AND phase NOT IN ('done','aborted')",
                (ident,),
            ).fetchone()
        pki.require(g is not None)
        result = json.loads(g["public"])
        state = (
            "revoked"
            if e["state"] == "revoked" or g["state"] == "revoked"
            else "expired"
            if self.clock() >= datetime.fromisoformat(result["chain_expires_at"])
            else "needs_attention"
            if e["error"]
            else "renewing"
            if pending
            else "automatic"
            if e["state"] == "active"
            else "installing"
        )
        result["renewal"] = dict(
            state=state,
            generation=e["active"],
            trust_generation=e["trust"],
            next_check=e["next_check"],
            last_success=e["last_success"],
            error=e["error"],
            authority_maintenance_due=(
                datetime.fromisoformat(result["issuer_expires_at"])
                <= self.clock() + timedelta(days=183)
                or datetime.fromisoformat(result["root_expires_at"])
                <= self.clock() + timedelta(days=366)
            ),
        )
        return result

    def begin(self, ident, rotation_id):
        e = self.enrollment(ident)
        current = self.current(ident)
        with self.tx(write=True) as db:
            prior = db.execute(
                "SELECT * FROM rotations WHERE enrollment=? AND phase NOT IN ('done','aborted')",
                (ident,),
            ).fetchone()
            if prior:
                return self._job(prior, e["project"])
            key, csr = (
                (None, None)
                if e["policy"]["role"] == "server"
                else pki.new_key_and_csr(e["policy"])
            )
            data = dict(
                key=key,
                csr=csr,
                ca=current["material"]["ca"],
                issuer_trust=current["material"]["issuer_trust"],
            )
            fresh = db.execute(
                "SELECT active,trust,state FROM enrollments WHERE id=?", (ident,)
            ).fetchone()
            pki.require(
                fresh["active"] == e["active"]
                and fresh["trust"] == e["trust"]
                and fresh["state"] == "active"
            )
            db.execute(
                "INSERT INTO rotations VALUES(?,?,?,?,?,?,?)",
                (
                    rotation_id,
                    ident,
                    "local_prepared",
                    e["active"],
                    e["trust"],
                    self.protect(e["project"], data),
                    self.clock().isoformat(),
                ),
            )
            self._event(db, ident, rotation_id, "rotation_prepared")
        return self.job(rotation_id)

    def _job(self, row, project):
        out = dict(row)
        out["material"] = self.unprotect(project, out.pop("encrypted"))
        return out

    def job(self, rotation_id):
        with self.tx() as db:
            row = db.execute(
                "SELECT r.*,e.project FROM rotations r JOIN enrollments e ON e.id=r.enrollment WHERE r.id=?",
                (rotation_id,),
            ).fetchone()
        pki.require(row is not None, "rotation missing")
        return self._job(row, row["project"])

    def save_job(self, rotation_id, phase, material):
        with self.tx(write=True) as db:
            row = db.execute(
                "SELECT r.*,e.project,e.state AS authorization FROM rotations r JOIN enrollments e ON e.id=r.enrollment WHERE r.id=?",
                (rotation_id,),
            ).fetchone()
            pki.require(
                row
                and row["authorization"] == "active"
                and row["phase"] not in ("done", "aborted")
            )
            transitions = {
                "local_prepared": {"local_prepared", "peer_prepared"},
                "peer_prepared": {"peer_prepared", "signed"},
                "signed": {"signed", "commit_sent"},
                "commit_sent": {"commit_sent", "peer_active"},
                "peer_active": {"peer_active", "proven"},
                "proven": {"proven", "confirmed"},
                "confirmed": {"confirmed"},
                "local_active": {"local_active", "retired"},
                "retired": {"retired"},
            }
            pki.require(
                phase in transitions.get(row["phase"], set()),
                "illegal rotation transition",
            )
            old = self.unprotect(row["project"], row["encrypted"])
            for field in (
                "key",
                "csr",
                "ca",
                "issuer_trust",
                "cert",
                "issuer_chain",
                "candidate",
            ):
                if old.get(field) is not None:
                    pki.require(
                        material.get(field) == old[field], "rotation material changed"
                    )
            db.execute(
                "UPDATE rotations SET phase=?,encrypted=?,updated=? WHERE id=?",
                (
                    phase,
                    self.protect(row["project"], material),
                    self.clock().isoformat(),
                    rotation_id,
                ),
            )

    def activate(self, rotation_id, candidate_generation, material):
        job = self.job(rotation_id)
        e = self.enrollment(job["enrollment"])
        pki.require(job["phase"] in ("confirmed", "local_active", "retired"))
        public = self.material_public(
            material, e["policy"], csr=job["material"]["csr"], renewal=True
        )
        with self.tx(write=True) as db:
            current = db.execute(
                "SELECT * FROM enrollments WHERE id=?", (e["id"],)
            ).fetchone()
            pki.require(
                current["state"] == "active" and current["trust"] == job["trust"]
            )
            denied = db.execute(
                "SELECT 1 FROM generations WHERE enrollment=? AND generation IN (?,?) AND state='revoked'",
                (e["id"], current["active"], candidate_generation),
            ).fetchone()
            pki.require(not denied, "revoked generation cannot be reactivated")
            prior = db.execute(
                "SELECT public,rotation FROM generations WHERE enrollment=? AND generation=?",
                (e["id"], candidate_generation),
            ).fetchone()
            if prior:
                pki.require(
                    prior["rotation"] == rotation_id
                    and json.loads(prior["public"]) == public
                    and current["active"] == candidate_generation
                )
                return
            pki.require(
                current["active"] == job["expected"]
                and candidate_generation > current["active"],
                "credential generation conflict",
            )
            db.execute(
                "UPDATE generations SET state='retiring' WHERE enrollment=? AND generation=?",
                (e["id"], current["active"]),
            )
            db.execute(
                "INSERT INTO generations VALUES(?,?,?,?,?,?,?)",
                (
                    e["id"],
                    candidate_generation,
                    e["trust"],
                    encode(public),
                    self.protect(e["project"], material),
                    "active",
                    rotation_id,
                ),
            )
            db.execute(
                "UPDATE enrollments SET active=? WHERE id=?",
                (candidate_generation, e["id"]),
            )
            db.execute(
                "UPDATE rotations SET phase='local_active' WHERE id=?", (rotation_id,)
            )
            self._event(
                db,
                e["id"],
                rotation_id,
                "credential_activated",
                {
                    "generation": candidate_generation,
                    "fingerprint": public["fingerprint"],
                },
            )

    def complete(self, rotation_id):
        job = self.job(rotation_id)
        if job["phase"] == "done":
            return
        pki.require(job["phase"] == "retired")
        with self.tx(write=True) as db:
            row = db.execute(
                "SELECT * FROM enrollments WHERE id=?", (job["enrollment"],)
            ).fetchone()
            pki.require(
                row and row["state"] == "active" and row["active"] > job["expected"]
            )
            db.execute(
                "UPDATE generations SET state='retired',encrypted=NULL WHERE enrollment=? AND state='retiring'",
                (row["id"],),
            )
            db.execute(
                "UPDATE rotations SET phase='done',encrypted=?,updated=? WHERE id=?",
                (
                    self.protect(row["project"], {}),
                    self.clock().isoformat(),
                    rotation_id,
                ),
            )
            db.execute(
                "UPDATE enrollments SET last_success=?,next_check=?,error=NULL WHERE id=?",
                (
                    self.clock().isoformat(),
                    (self.clock() + timedelta(hours=12)).isoformat(),
                    row["id"],
                ),
            )
            self._event(db, row["id"], rotation_id, "rotation_completed")

    def failed(self, ident, code="renewal_failed"):
        pki.require(
            code
            in (
                "renewal_failed",
                "peer_unavailable",
                "credential_expired",
                "clock_error",
            )
        )
        with self.tx(write=True) as db:
            db.execute(
                "UPDATE enrollments SET error=?,next_check=? WHERE id=?",
                (code, (self.clock() + timedelta(hours=1)).isoformat(), ident),
            )
            self._event(db, ident, None, code)

    def revoke(self, ident, generation=None):
        with self.tx(write=True) as db:
            if generation is None:
                db.execute(
                    "UPDATE enrollments SET state='revoked' WHERE id=?", (ident,)
                )
            else:
                db.execute(
                    "UPDATE generations SET state='revoked',encrypted=NULL WHERE enrollment=? AND generation=?",
                    (ident, generation),
                )
            self._event(db, ident, None, "revoked", {"generation": generation})

    def due(self):
        with self.tx() as db:
            rows = db.execute(
                "SELECT e.id,g.public,e.next_check,EXISTS(SELECT 1 FROM rotations r WHERE r.enrollment=e.id AND r.phase NOT IN ('done','aborted')) AS pending "
                "FROM enrollments e JOIN generations g ON g.enrollment=e.id AND g.generation=e.active WHERE e.state='active'"
            ).fetchall()
        now = self.clock()
        due = []
        for row in rows:
            if row["next_check"] and datetime.fromisoformat(row["next_check"]) > now:
                continue
            if row["pending"] or datetime.fromisoformat(
                json.loads(row["public"])["chain_expires_at"]
            ) <= now + timedelta(days=30):
                due.append(row["id"])
            else:
                self.defer(row["id"])
        return due

    def list_enrollments(self):
        with self.tx() as db:
            ids = [
                r["id"] for r in db.execute("SELECT id FROM enrollments ORDER BY id")
            ]
        return [self.enrollment(i) for i in ids]

    def defer(self, ident):
        with self.tx(write=True) as db:
            db.execute(
                "UPDATE enrollments SET next_check=?,error=NULL WHERE id=?",
                ((self.clock() + timedelta(hours=12)).isoformat(), ident),
            )

    def waiting(self, ident):
        with self.tx(write=True) as db:
            db.execute(
                "UPDATE enrollments SET next_check=?,error=NULL WHERE id=?",
                ((self.clock() + timedelta(minutes=1)).isoformat(), ident),
            )
