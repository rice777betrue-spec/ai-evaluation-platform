"""xy-eval/2 execution in an existing service. Never starts/stops a device service."""

import json
from time import monotonic, sleep
from uuid import uuid4

from sqlalchemy import select
from app import models as m
from app.core.db import Session
from .adapter import XiyueAdapter
from .bindings import BindingError
from .ledger import Ledger
from .transport import NotSent, remaining
from . import protocol_v2 as p


class ResidentLedger(Ledger):
    def __init__(self, binding):
        super().__init__(binding)
        with self.tx(write=True) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS request_resources(id TEXT PRIMARY KEY, owner TEXT NOT NULL, state TEXT NOT NULL)"
            )

    def gate(self, db):
        owner = (self.b.owner,)
        for sql in (
            "SELECT 1 FROM holds WHERE owner=?",
            "SELECT 1 FROM controls WHERE owner=? AND state='open' LIMIT 1",
            "SELECT 1 FROM requests r WHERE owner=? AND state IN ('sent','unknown') AND NOT EXISTS (SELECT 1 FROM request_resources x WHERE x.id=r.id AND x.owner=r.owner AND x.state='released') LIMIT 1",
            "SELECT 1 FROM request_resources WHERE owner=? AND state!='released' LIMIT 1",
        ):
            if db.execute(sql, owner).fetchone():
                raise BindingError(
                    "先前请求的资源尚未确认回收；正在按原编号核对，不会重新执行。"
                )

    def start_control(self, op, sid):
        # A logical session is not ownership of the shared lamp/model/speaker.
        with self.tx(write=True) as db:
            self.gate(db)
            gen = self.session(db, sid)["gen"] if sid else None
            ident = uuid4().hex
            db.execute(
                "INSERT INTO controls VALUES(?,?,?,?,?,?,?)",
                (ident, self.b.owner, self.b.stamp, op, sid, gen, "open"),
            )
            return ident, gen

    def hold(self, reason):
        if reason in ("session_close_unconfirmed", "session_close_refused"):
            # These are only raised for proven NotSent/not_dispatched cleanup in the
            # shared adapter. v2 close has no hardware effects; retain the denied
            # control and active session for automatic cleanup, not a permanent hold.
            return
        super().hold(reason)

    def resource(self, ident, state):
        with self.tx(write=True) as db:
            db.execute(
                "INSERT INTO request_resources VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "state=CASE WHEN request_resources.state='released' THEN 'released' ELSE excluded.state END",
                (ident, self.b.owner, state),
            )

    def receipts(self):
        result = super().receipts()
        with self.tx() as db:
            released = {
                row[0]
                for row in db.execute(
                    "SELECT id FROM request_resources WHERE owner=? AND state='released'",
                    (self.b.owner,),
                )
            }
            pending = [
                dict(r)
                for r in db.execute(
                    "SELECT r.id,r.run,r.case_id,r.turn,r.sid,r.gen,r.state "
                    "FROM requests r JOIN request_resources x ON x.id=r.id AND x.owner=r.owner "
                    "WHERE r.owner=? AND x.state!='released'",
                    (self.b.owner,),
                )
            ]
        result["requests"] = [r for r in result["requests"] if r["id"] not in released]
        known = {r["id"] for r in result["requests"]}
        result["requests"].extend(r for r in pending if r["id"] not in known)
        return result

    def cancel_intent(self, row):
        # Stable independent control key; an uncertain cancellation is queried, never replayed.
        ident = "cancel-" + p.digest([self.b.owner, row["id"]])
        with self.tx(write=True) as db:
            prior = db.execute("SELECT * FROM controls WHERE id=?", (ident,)).fetchone()
            if prior:
                p.claim(
                    prior["owner"] == self.b.owner and prior["stamp"] == self.b.stamp
                )
                return ident, False
            ids = json.loads(row["correlation"])
            db.execute(
                "INSERT INTO controls VALUES(?,?,?,?,?,?,?)",
                (
                    ident,
                    self.b.owner,
                    self.b.stamp,
                    "cancel",
                    ids["session_id"],
                    ids["generation"],
                    "open",
                ),
            )
            return ident, True

    def finish_cancel(self, ident, state):
        with self.tx(write=True) as db:
            db.execute(
                "UPDATE controls SET state=? WHERE id=? AND owner=? AND op='cancel'",
                (state, ident, self.b.owner),
            )


class ResidentAdapter(XiyueAdapter):
    protocol = p
    ledger_type = ResidentLedger

    def __init__(self, binding):
        super().__init__(binding)
        self._traces = {}
        self.orphan_creates = []

    def create_session(self):
        try:
            return super().create_session()
        except BindingError:
            self.orphan_creates = [
                v["id"] for v in self.book.receipts()["controls"] if v["op"] == "create"
            ]
            raise

    def end_if_active(self, sid):
        # Discovery may already have closed an idle session before pinning a new
        # runtime. Retiring its old in-memory owner needs no request or current identity.
        with self.book.tx() as db:
            row = db.execute(
                "SELECT active FROM sessions WHERE owner=? AND sid=? AND stamp=?",
                (self.b.owner, sid, self.b.stamp),
            ).fetchone()
            if row and not row["active"]:
                return
        super().end_if_active(sid)

    def verify(self, *, historical=True, deadline=None):
        self.current()
        values = {}
        end = deadline or monotonic() + 4
        for kind in ("capabilities", "health", "manifest", "profile"):
            code, data = self.wire.exchange("GET", "/" + kind, deadline=end)
            p.claim(code == 200, "常驻业务服务未就绪；没有发送测试问题")
            values[kind] = p.checked(data, kind)
        p.discovery(
            values["capabilities"],
            values["health"],
            values["manifest"],
            values["profile"],
            self.b.mode,
        )
        p.claim(
            values["manifest"] == self.b.manifest
            and values["profile"] == self.b.profile,
            "排队后设备版本已变化；本任务不会静默换模型执行",
        )
        if historical:
            code, manifest = self.wire.exchange(
                "GET", "/manifests/" + self.b.manifest["manifest_id"], deadline=end
            )
            p.claim(code == 200 and manifest == self.b.manifest)
        self.book.verify(values["capabilities"])
        return self.b.snapshot()

    def _raw_trace(self, row, trace_id, deadline=None):
        code, data = self.wire.exchange(
            "GET", "/traces/" + trace_id, deadline=deadline or monotonic() + 3
        )
        p.claim(code == 200, "尚未获得对应的真实运行链路")
        trace = p.decode_trace(data, json.loads(row["correlation"]), trace_id)
        self.book.seal(row["id"], "trace", p.digest(data))
        self._traces[trace_id] = trace
        return trace

    def _result(self, data, row):
        p.checked(data, "result")
        p.associated(data, json.loads(row["correlation"]))
        trace = (
            self._raw_trace(
                row, data["trace_id"], getattr(self, "_result_deadline", None)
            )
            if data["trace_id"] and self.b.mode == "business"
            else None
        )
        result = p.decode_result(
            data, json.loads(row["correlation"]), json.loads(row["effective"]), trace
        )
        self.book.seal(row["id"], "result", p.digest(data))
        self.book.resource(row["id"], data["resource_state"])
        self.book.finish(
            row["id"],
            "unknown" if data["status"] == "unknown" else "done",
            result.trace_id,
        )
        if data["error"] and data["error"]["code"] == "isolation_unavailable":
            self.book.hold("isolation_unavailable")
        return result

    def get_trace(self, trace_id):
        if trace_id in self._traces:
            return self._traces[trace_id]
        self.current()
        return self._raw_trace(self.book.request(trace_id, by_trace=True), trace_id)

    def stop_requested(self, row):
        ids = json.loads(row["correlation"])
        with Session() as db:
            lifecycle = db.scalar(
                select(m.Run.lifecycle).where(
                    m.Run.project_id == self.b.project_id, m.Run.id == ids["run_id"]
                )
            )
        return lifecycle in ("stopping", "stopped")

    def cancel(self, ident, *, deadline=None):
        self.current()
        row = self.book.request(ident)
        ids = json.loads(row["correlation"])
        control, fresh = self.book.cancel_intent(row)
        end = deadline or monotonic() + 4
        if fresh:
            body = {
                k: ids[k]
                for k in (
                    "mode",
                    "request_id",
                    "session_id",
                    "generation",
                    "manifest_id",
                )
            }
            body.update(wire_version=p.WIRE, kind="cancel_request")
            try:
                code, data = self.wire.exchange(
                    "POST",
                    "/requests/" + ident + "/cancel",
                    body=body,
                    headers={
                        "Idempotency-Key": control,
                        "If-Match": f'"{ids["generation"]}"',
                    },
                    deadline=end,
                )
            except NotSent:
                self.book.finish_cancel(control, "denied")
                return False
            except Exception:
                return False  # persistent key is reconciled with GET; never repost
        else:
            code, data = self.wire.exchange("GET", "/controls/" + control, deadline=end)
        return self._cancel_receipt(control, ident, code, data)

    def _cancel_receipt(self, control, request, code, data):
        p.claim(code in (200, 202))
        p.checked(data, "control")
        p.claim(
            (data["control_id"], data["operation"], data["request_id"], data["mode"])
            == (control, "cancel", request, self.b.mode)
        )
        if data["state"] in ("accepted", "dispatched"):
            return False
        self.book.seal(control, "cancel", p.digest(data))
        # Failed/unknown controls no longer gate globally when original request proves release.
        self.book.finish_cancel(
            control, "done" if data["state"] == "completed" else data["state"]
        )
        if data["resource_state"] == "released":
            self.book.resource(request, "released")
        return data["state"] == "completed"

    def _receive(self, row, reply, end, *, posted=False):
        # Delegate terminal/error normalization to the shared adapter, add only v2 cancellation.
        while reply[0] == 202:
            data = p.checked(reply[1], "pending")
            p.associated(data, json.loads(row["correlation"]))
            if not getattr(self, "_read_only", False) and self.stop_requested(row):
                self.cancel(row["id"], deadline=min(end, monotonic() + 4))
            sleep(min(0.05, remaining(end)))
            self.current()
            reply = self.wire.exchange("GET", "/requests/" + row["id"], deadline=end)
            posted = False
        self._result_deadline = min(end, monotonic() + 3)
        return super()._receive(row, reply, end, posted=posted)

    def read_request(self, ident, deadline=None):
        self._read_only = True
        try:
            return super().read_request(ident, deadline)
        finally:
            self._read_only = False

    def reconcile(self):
        """Read original receipts only. Recovery does not execute, reload, or invent success."""
        receipts = self.book.receipts()
        with self.book.tx() as db:
            cancel_rows = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM controls WHERE owner=? AND stamp=? AND op='cancel' AND state='open'",
                    (self.b.owner, self.b.stamp),
                )
            ]
            requests = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM requests WHERE owner=? AND stamp=?",
                    (self.b.owner, self.b.stamp),
                )
            ]
        for control in cancel_rows:
            request = next(
                (
                    r
                    for r in requests
                    if "cancel-" + p.digest([self.b.owner, r["id"]]) == control["id"]
                ),
                None,
            )
            if request:
                try:
                    code, data = self.wire.exchange(
                        "GET", "/controls/" + control["id"], deadline=monotonic() + 2
                    )
                    self._cancel_receipt(control["id"], request["id"], code, data)
                except Exception:
                    pass
        for control in receipts["controls"]:
            if control["op"] != "cancel":
                try:
                    self.read_control(control["id"])
                except Exception:
                    pass
        for request in receipts["requests"]:
            try:
                self.read_request(request["id"], monotonic() + 2)
            except Exception:
                pass

    def reclaim_resources(self):
        """For an abandoned platform task only: cancel its original request, never replay it."""
        self.reconcile()
        for row in self.book.receipts()["requests"]:
            self.cancel(row["id"])
        self.reconcile()

    def health_check(self):
        try:
            self.reconcile()
            self.book.available()
            self.verify(historical=False)
            return True
        except (ValueError, BindingError, TimeoutError, RuntimeError):
            return False
