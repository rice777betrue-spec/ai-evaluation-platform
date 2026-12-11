"""Durable dispatch receipts, separate from evaluation DB transactions. No test text or keys."""

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from time import time
from uuid import uuid4

from app.core.db import db_url

from .bindings import BindingError
from .protocol import CORRELATION, claim, digest

DDL = """
CREATE TABLE IF NOT EXISTS identities(cert TEXT PRIMARY KEY, owner TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS verified(owner TEXT, revision TEXT, stamp TEXT NOT NULL, caps TEXT NOT NULL,
 checked_at REAL NOT NULL, PRIMARY KEY(owner,revision));
CREATE TABLE IF NOT EXISTS manifests(owner TEXT, manifest_id TEXT, digest TEXT NOT NULL,
 PRIMARY KEY(owner,manifest_id));
CREATE TABLE IF NOT EXISTS holds(owner TEXT PRIMARY KEY, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(owner TEXT, sid TEXT, stamp TEXT NOT NULL, gen INTEGER NOT NULL,
 ttl INTEGER NOT NULL, expires REAL NOT NULL, active INTEGER NOT NULL, PRIMARY KEY(owner,sid));
CREATE TABLE IF NOT EXISTS controls(id TEXT PRIMARY KEY, owner TEXT NOT NULL, stamp TEXT NOT NULL,
 op TEXT NOT NULL, sid TEXT, gen INTEGER, state TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS control_owner ON controls(owner,state);
CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, owner TEXT NOT NULL, stamp TEXT NOT NULL, sid TEXT NOT NULL,
 gen INTEGER NOT NULL, turn INTEGER NOT NULL, run TEXT NOT NULL, case_id TEXT NOT NULL, signature TEXT NOT NULL,
 correlation TEXT NOT NULL, effective TEXT NOT NULL, state TEXT NOT NULL, trace TEXT,
 UNIQUE(owner,sid,gen,turn), UNIQUE(owner,run,case_id,turn), UNIQUE(owner,trace));
CREATE INDEX IF NOT EXISTS request_owner ON requests(owner,state);
CREATE TABLE IF NOT EXISTS receipts(id TEXT, kind TEXT, digest TEXT NOT NULL, PRIMARY KEY(id,kind));
"""


def ensure(ok, msg):
    if not ok:
        raise BindingError(msg)


def ledger_path(database):
    return Path(str(database) + ".xiyue-ledger.sqlite3")


class Ledger:
    def __init__(self, binding):
        self.b = binding
        self.path = ledger_path(db_url().database)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(DDL)

    @contextmanager
    def tx(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    def bind_identity(self):
        # Remember ownership across registry edits, before authenticating even a GET.
        b = self.b
        scope = f"{b.owner}:{b.mode}:{b.environment}"
        with self.tx(write=True) as db:
            db.execute(
                "INSERT OR IGNORE INTO identities VALUES (?,?)", (b.identity, scope)
            )
            ensure(
                db.execute(
                    "SELECT owner FROM identities WHERE cert=?", (b.identity,)
                ).fetchone()[0]
                == scope,
                "客户端证书已经属于其他绑定",
            )

    def verify(self, caps):
        b = self.b
        with self.tx(write=True) as db:
            # A revision/credential change must not repurpose a published manifest ID.
            mid, fingerprint = b.manifest["manifest_id"], digest(b.manifest)
            db.execute(
                "INSERT OR IGNORE INTO manifests VALUES(?,?,?)",
                (b.owner, mid, fingerprint),
            )
            ensure(
                db.execute(
                    "SELECT digest FROM manifests WHERE owner=? AND manifest_id=?",
                    (b.owner, mid),
                ).fetchone()[0]
                == fingerprint,
                "已发布的制品清单 ID 不得改写；请发布新的清单 ID",
            )
            data = json.dumps(caps, sort_keys=True)
            prior = db.execute(
                "SELECT stamp,caps FROM verified WHERE owner=? AND revision=?",
                (b.owner, b.revision),
            ).fetchone()
            ensure(
                not prior
                or (prior["stamp"] == b.stamp and json.loads(prior["caps"]) == caps),
                "清单、身份或能力已变化，请管理员创建新的绑定修订",
            )
            db.execute(
                "INSERT INTO verified VALUES(?,?,?,?,?) ON CONFLICT(owner,revision) DO UPDATE SET checked_at=excluded.checked_at",
                (b.owner, b.revision, b.stamp, data, time()),
            )

    def cached(self):
        with self.tx() as db:
            row = db.execute(
                "SELECT caps,checked_at FROM verified WHERE owner=? AND revision=? AND stamp=?",
                (self.b.owner, self.b.revision, self.b.stamp),
            ).fetchone()
        ensure(
            row and time() - 86400 <= row["checked_at"] <= time() + 1,
            "请在项目管理中检查小夜灯连接和版本，再提交评测",
        )
        return json.loads(row["caps"])

    def gate(self, db):
        owner = (self.b.owner,)
        for sql in (
            "SELECT 1 FROM holds WHERE owner=?",
            "SELECT 1 FROM controls WHERE owner=? AND state='open' LIMIT 1",
            "SELECT 1 FROM requests WHERE owner=? AND state IN ('sent','unknown') LIMIT 1",
        ):
            ensure(
                not db.execute(sql, owner).fetchone(),
                "此绑定有未核实的操作或隔离异常；已阻止派发，请管理员只读对账",
            )

    def available(self):
        with self.tx() as db:
            self.gate(db)

    def hold(self, reason):
        with self.tx(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO holds VALUES(?,?)", (self.b.owner, reason)
            )

    def session(self, db, sid):
        row = db.execute(
            "SELECT * FROM sessions WHERE owner=? AND sid=? AND stamp=? AND active=1",
            (self.b.owner, sid, self.b.stamp),
        ).fetchone()
        ensure(row, "此绑定没有该有效会话；请重新开始评测")
        return row

    def require_continuation(self, run):
        # Only a completed, unexpired generation can take another instant turn.
        # The worker repeats the checks at dispatch; this is a local admission check.
        with self.tx() as db:
            row = db.execute(
                "SELECT 1 FROM requests r JOIN sessions s ON r.owner=s.owner AND r.sid=s.sid "
                "AND r.gen=s.gen AND r.stamp=s.stamp WHERE r.owner=? AND r.stamp=? AND r.run=? "
                "AND r.state='done' AND s.active=1 AND s.expires>?",
                (self.b.owner, self.b.stamp, run, time()),
            ).fetchone()
            ensure(row, "测试会话已结束或过期，请开始新对话")

    def start_control(self, op, sid):
        with self.tx(write=True) as db:
            self.gate(db)
            gen = self.session(db, sid)["gen"] if sid else None
            if op == "create" and self.b.mode == "business":
                ensure(
                    not db.execute(
                        "SELECT 1 FROM sessions WHERE owner=? AND active=1",
                        (self.b.owner,),
                    ).fetchone(),
                    "专用测试灯已被会话占用；请结束原会话或对账回收",
                )
            ident = uuid4().hex
            db.execute(
                "INSERT INTO controls VALUES(?,?,?,?,?,?,?)",
                (ident, self.b.owner, self.b.stamp, op, sid, gen, "open"),
            )
            return ident, gen

    def control(self, ident):
        with self.tx() as db:
            row = db.execute(
                "SELECT * FROM controls WHERE id=? AND owner=? AND stamp=?",
                (ident, self.b.owner, self.b.stamp),
            ).fetchone()
            ensure(row, "此绑定没有该控制记录")
            return dict(row)

    def finish_control(self, ident, session=None, *, denied=False):
        b = self.b
        with self.tx(write=True) as db:
            c = db.execute(
                "SELECT * FROM controls WHERE owner=? AND stamp=? AND id=?",
                (b.owner, b.stamp, ident),
            ).fetchone()
            claim(c is not None)
            if c["state"] != "open":
                return
            if denied:
                db.execute("UPDATE controls SET state='denied' WHERE id=?", (ident,))
                return
            if c["op"] == "close":
                claim(session is None)
                cur = db.execute(
                    "UPDATE sessions SET active=0 WHERE owner=? AND sid=? AND gen=? AND stamp=? AND active=1",
                    (b.owner, c["sid"], c["gen"], b.stamp),
                )
                claim(cur.rowcount == 1)
            else:
                claim(
                    session["mode"] == b.mode
                    and session["manifest_id"] == b.manifest["manifest_id"]
                )
                sid, gen, ttl = (
                    session["session_id"],
                    session["generation"],
                    session["idle_ttl_s"],
                )
                if c["op"] == "create":
                    claim(gen == 1)
                    db.execute(
                        "INSERT INTO sessions VALUES(?,?,?,?,?,?,1)",
                        (b.owner, sid, b.stamp, gen, ttl, time() + ttl),
                    )
                else:
                    claim(sid == c["sid"] and gen == c["gen"] + 1)
                    cur = db.execute(
                        "UPDATE sessions SET gen=?,ttl=?,expires=? WHERE owner=? AND sid=? AND stamp=? AND gen=? AND active=1",
                        (gen, ttl, time() + ttl, b.owner, sid, b.stamp, c["gen"]),
                    )
                    claim(cur.rowcount == 1)
            db.execute(
                "UPDATE controls SET state='done',sid=COALESCE(sid,?) WHERE id=?",
                (session["session_id"] if session else None, ident),
            )

    def reserve(self, q, wire, signature, effective):
        b = self.b
        with self.tx(write=True) as db:
            s = self.session(db, q.session_id)
            ensure(s["gen"] == wire["generation"], "会话代际已变化")
            old = db.execute(
                "SELECT * FROM requests WHERE owner=? AND ((sid=? AND gen=? AND turn=?) OR (run=? AND case_id=? AND turn=?))",
                (
                    b.owner,
                    q.session_id,
                    s["gen"],
                    q.turn_id,
                    q.run_id,
                    q.case_id,
                    q.turn_id,
                ),
            ).fetchall()
            if old:
                ensure(
                    len(old) == 1
                    and old[0]["signature"] == signature
                    and old[0]["stamp"] == b.stamp,
                    "同一轮已被其他请求占用",
                )
                return dict(old[0]), False
            self.gate(db)
            ensure(time() < s["expires"], "测试会话已过期，请重新开始")
            last = (
                db.execute(
                    "SELECT MAX(turn) FROM requests WHERE owner=? AND sid=? AND gen=?",
                    (b.owner, q.session_id, s["gen"]),
                ).fetchone()[0]
                or 0
            )
            ensure(q.turn_id == last + 1, "测试轮次必须依次提交")
            corr = {k: wire[k] for k in CORRELATION}
            db.execute(
                "INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    wire["request_id"],
                    b.owner,
                    b.stamp,
                    q.session_id,
                    s["gen"],
                    q.turn_id,
                    q.run_id,
                    q.case_id,
                    signature,
                    json.dumps(corr),
                    json.dumps(effective),
                    "sent",
                ),
            )
            db.execute(
                "UPDATE sessions SET expires=? WHERE owner=? AND sid=?",
                (time() + s["ttl"], b.owner, q.session_id),
            )
            return {
                "id": wire["request_id"],
                "correlation": json.dumps(corr),
                "effective": json.dumps(effective),
                "state": "sent",
            }, True

    def request(self, ident, *, by_trace=False):
        column = "trace" if by_trace else "id"
        with self.tx() as db:
            row = db.execute(
                f"SELECT * FROM requests WHERE owner=? AND stamp=? AND {column}=?",
                (self.b.owner, self.b.stamp, ident),
            ).fetchone()
            if not row:
                raise KeyError("此绑定没有该回执")
            return dict(row)

    def seal(self, ident, kind, fingerprint):
        # These fingerprints are internal consistency checks,
        # not authorization tokens. Never retain raw inputs, replies or trace bodies.
        with self.tx(write=True) as db:
            db.execute(
                "INSERT OR IGNORE INTO receipts VALUES(?,?,?)",
                (ident, kind, fingerprint),
            )
            same = (
                db.execute(
                    "SELECT digest FROM receipts WHERE id=? AND kind=?", (ident, kind)
                ).fetchone()[0]
                == fingerprint
            )
            if not same:
                db.execute(
                    "INSERT OR REPLACE INTO holds VALUES(?,?)",
                    (self.b.owner, "frozen_receipt_changed"),
                )
        claim(same, "已冻结的设备回执发生变化，绑定已暂停")

    def by_run(self, rid):
        with self.tx() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,case_id,turn,sid,gen,state,trace FROM requests WHERE owner=? AND run=?",
                    (self.b.owner, rid),
                )
            ]

    def finish(self, ident, state, trace=None):
        with self.tx(write=True) as db:
            db.execute(
                "UPDATE requests SET state=?,trace=COALESCE(?,trace) WHERE owner=? AND stamp=? AND id=? AND state IN ('sent','unknown')",
                (state, trace, self.b.owner, self.b.stamp, ident),
            )

    def receipts(self):
        with self.tx() as db:
            return {
                k: [dict(r) for r in db.execute(sql, (self.b.owner,))]
                for k, sql in {
                    "controls": "SELECT id,op,sid,gen,state FROM controls WHERE owner=? AND state='open'",
                    "requests": "SELECT id,run,case_id,turn,sid,gen,state FROM requests WHERE owner=? AND state IN ('sent','unknown')",
                    "sessions": "SELECT sid,gen,expires FROM sessions WHERE owner=? AND active=1",
                    "holds": "SELECT reason FROM holds WHERE owner=?",
                }.items()
            }
