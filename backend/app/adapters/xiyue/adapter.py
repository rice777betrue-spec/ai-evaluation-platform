"""The two product modes share a wire contract, never a credential or session."""

import json
from time import monotonic, sleep
from uuid import uuid4

from app.adapters.contract import (
    VERSION,
    Adapter,
    AdapterError,
    CapabilityError,
    EvaluationResponse,
    Source,
    Status,
)
from app.adapters.validation import preflight

from . import protocol as p
from .bindings import BindingError, resolve
from .ledger import Ledger
from .transport import Channel, NotSent, Offline, remaining


class XiyueAdapter(Adapter):
    protocol = p
    ledger_type = Ledger

    def __init__(self, binding):
        self.b = binding
        self.wire = Channel(binding)
        self.book = self.ledger_type(binding)
        self.book.bind_identity()

    def current(self):
        b = self.b
        if resolve(b.project_id, b.target_id, b.adapter).stamp != b.stamp:
            raise BindingError("绑定修订已改变，需要重新开始评测")

    def verify(self, *, historical=True, deadline=None):
        """Read-only at the product; pin the validated manifest + capabilities locally."""
        self.current()
        b = self.b
        end = deadline or monotonic() + 4

        def get(route, kind):
            code, data = self.wire.exchange("GET", route, deadline=end)
            self.protocol.claim(code == 200, "小夜灯未就绪或不可用")
            self.protocol.checked(data, kind)
            self.protocol.claim(data["mode"] == b.mode)
            return data

        caps = get("/capabilities", "capabilities")
        self.protocol.capabilities(caps)
        active = get("/health", "health")
        mf = b.manifest
        self.protocol.claim(
            active["ready"] and active["manifest_id"] == mf["manifest_id"],
            "小夜灯未就绪或版本不符",
        )
        self.protocol.claim(
            get("/manifest", "manifest") == mf and mf["load_verified"],
            "运行制品与已批准清单不符",
        )
        if historical:
            self.protocol.claim(
                get("/manifests/" + mf["manifest_id"], "manifest") == mf,
                "无法核对不可变历史清单",
            )
        self.current()
        self.book.verify(caps)
        return b.snapshot()

    def get_capabilities(self):
        self.current()
        return self.protocol.capabilities(self.book.cached())

    def health_check(self):
        try:
            self.book.available()
            self.verify(historical=False)
            return True
        except (BindingError, Offline, ValueError, TimeoutError):
            return False

    def close(self):
        # Per-exchange HTTPS connections have already been closed; no remote mutation.
        pass

    def _read_control(self, ident, end):
        row = self.book.control(ident)
        while True:
            self.current()
            code, data = self.wire.exchange("GET", "/controls/" + ident, deadline=end)
            self.protocol.claim(code in (200, 202))
            self.protocol.checked(data, "control")
            self.protocol.claim(
                (data["control_id"], data["operation"], data["mode"])
                == (ident, row["op"], self.b.mode)
            )
            if code == 200:
                self.protocol.claim(
                    data["state"] == "completed",
                    "控制回执：" + data["state"] + "；未确认完成，绑定保持隔离",
                )
                self.book.seal(ident, "control_session", self.protocol.digest(data["session"]))
                self.book.finish_control(ident, data["session"])
                return data["session"]
            self.protocol.claim(data["state"] in ("accepted", "dispatched"))
            sleep(min(0.1, remaining(end)))

    def read_control(self, ident):
        return self._read_control(ident, monotonic() + 2)

    def _control(self, op, sid=None):
        self.current()
        if op != "close":
            try:
                self.verify(historical=False)
            except (ValueError, Offline, TimeoutError):
                raise BindingError(
                    "小夜灯未通过隔离和制品检查；未发起会话操作"
                ) from None
        ident, gen = self.book.start_control(op, sid)
        route = {
            "create": "/sessions",
            "reset": f"/sessions/{sid}/reset",
            "close": f"/sessions/{sid}",
        }[op]
        headers = {"Idempotency-Key": ident}
        body = None
        if sid:
            headers["If-Match"] = f'"{gen}"'
        if op == "create":
            body = {
                "wire_version": self.protocol.WIRE,
                "kind": "create_session",
                "mode": self.b.mode,
                "manifest_id": self.b.manifest["manifest_id"],
            }
        try:
            code, data = self.wire.exchange(
                "DELETE" if op == "close" else "POST",
                route,
                body=body,
                headers=headers,
                deadline=monotonic() + 4,
            )
            if code in (400, 401, 403, 404, 409, 410, 412, 422, 503):
                err = self.protocol.checked(data, "problem")
                if err["dispatch"] == "not_dispatched":
                    if err["code"] == "isolation_unavailable":
                        self.book.hold("isolation_unavailable")
                    # An unconfirmed reset/cleanup must not allow another evaluation on this binding.
                    if op != "create":
                        self.book.hold("session_" + op + "_refused")
                    self.book.finish_control(ident, denied=True)
                    raise BindingError("小夜灯未接受会话操作：" + err["code"])
            if op == "close":
                self.protocol.claim(code == 204 and data is None)
            else:
                self.protocol.claim(code == (201 if op == "create" else 200))
                self.protocol.checked(data, "session")
            self.book.seal(ident, "control_session", self.protocol.digest(data))
            self.book.finish_control(ident, data)
            return data
        except NotSent:
            if op != "create":
                self.book.hold("session_" + op + "_unconfirmed")
            self.book.finish_control(ident, denied=True)
            raise BindingError("未建立测试连接；会话操作未派发") from None
        except BindingError:
            raise
        except Exception:  # noqa: BLE001 -- a post-dispatch fault is never permission to retry
            # A lost create response can be recovered by its original control id. Never POST again.
            try:
                return self.read_control(ident)
            except Exception:  # noqa: BLE001 -- a post-dispatch fault is never permission to retry
                raise BindingError(
                    "会话操作结果未确认，已暂停此绑定。请按控制回执只读对账。"
                ) from None

    def create_session(self):
        return self._control("create")["session_id"]

    def reset_session(self, session_id):
        self._control("reset", session_id)

    def close_session(self, session_id):
        self.end_if_active(session_id)

    def end_if_active(self, sid):
        self.current()
        with self.book.tx() as db:
            row = db.execute(
                "SELECT active FROM sessions WHERE owner=? AND sid=? AND stamp=?",
                (self.b.owner, sid, self.b.stamp),
            ).fetchone()
            if not row:
                raise BindingError("未找到该绑定的会话")
            if not row["active"]:
                return
        self._control("close", sid)

    def _result(self, data, row):
        ids = json.loads(row["correlation"])
        r = self.protocol.decode_result(data, ids, json.loads(row["effective"]))
        if data["error"] and data["error"]["code"] == "isolation_unavailable":
            self.book.hold("isolation_unavailable")
        self.book.seal(row["id"], "result", self.protocol.digest(data))
        self.book.finish(
            row["id"], "unknown" if r.status == Status.UNKNOWN else "done", r.trace_id
        )
        return r

    def _receive(self, row, reply, end, *, posted=False):
        ids = json.loads(row["correlation"])
        while True:
            remaining(end)
            code, data = reply
            if code == 200:
                return self._result(data, row)
            if posted and code in (400, 401, 403, 404, 409, 410, 412, 422, 503):
                err = self.protocol.checked(data, "problem")
                if err["dispatch"] == "not_dispatched":
                    if err["code"] == "isolation_unavailable":
                        self.book.hold("isolation_unavailable")
                    # Only explicit pre-dispatch proof; a generic 404/503 is not enough.
                    self.book.finish(row["id"], "denied")
                    busy = err["code"] in (
                        "not_ready",
                        "resource_busy",
                        "unavailable",
                        "not_dispatched",
                    )
                    return EvaluationResponse(
                        VERSION,
                        ids["turn_id"],
                        Status.FAILED if busy else Status.REJECTED,
                        None,
                        None,
                        Source.REAL,
                        extensions={
                            "xiyue": {
                                k: ids[k]
                                for k in (
                                    "request_id",
                                    "mode",
                                    "session_id",
                                    "manifest_id",
                                    "generation",
                                )
                            }
                        },
                        error=AdapterError(
                            "not_dispatched" if busy else err["code"],
                            "小夜灯未派发：" + err["code"],
                            "preflight",
                        ),
                    )
            self.protocol.claim(code == 202)
            self.protocol.checked(data, "pending")
            self.protocol.associated(data, ids)
            sleep(min(0.05, remaining(end)))
            posted = False
            self.current()
            reply = self.wire.exchange("GET", "/requests/" + row["id"], deadline=end)

    def read_request(self, ident, deadline=None):
        self.current()
        end = deadline or monotonic() + 3
        row = self.book.request(ident)
        return self._receive(
            row, self.wire.exchange("GET", "/requests/" + ident, deadline=end), end
        )

    def execute(self, q, *, deadline):
        b = self.b

        def fail(state, code, msg, phase, ext=None):
            return EvaluationResponse(
                VERSION,
                q.turn_id,
                state,
                None,
                None,
                Source.REAL,
                extensions={"xiyue": ext} if ext else {},
                error=AdapterError(code, msg, phase),
            )

        try:
            caps = self.get_capabilities()
            preflight(q, caps)
            with self.book.tx() as db:
                s = self.book.session(db, q.session_id)
            self.protocol.claim(
                "\x00" not in q.input and q.input.strip(), "请输入不含 NUL 的测试文本"
            )
            wire = {
                "wire_version": self.protocol.WIRE,
                "kind": "execute",
                "spec_version": VERSION,
                "mode": b.mode,
                "request_id": uuid4().hex,
                "run_id": q.run_id,
                "case_id": q.case_id,
                "turn_id": q.turn_id,
                "input": q.input,
                "config": q.config,
                "session_id": q.session_id,
                "generation": s["gen"],
                "manifest_id": b.manifest["manifest_id"],
                "remaining_ms": max(1, int(remaining(deadline) * 1000)),
                "require_isolation": True,
                "require_trace": q.require_trace,
            }
            self.protocol.checked(wire, "execute")
            self.protocol.claim(len(self.protocol.canonical(wire).encode()) <= self.protocol.MAX_BYTES, "小夜灯请求太大")
            signature = self.protocol.digest(
                [
                    b.owner,
                    {
                        k: v
                        for k, v in wire.items()
                        if k not in ("request_id", "remaining_ms")
                    },
                ]
            )
            row, fresh = self.book.reserve(
                q, wire, signature, self.protocol.expected_config(b.manifest, q.config)
            )
        except TimeoutError:
            return fail(
                Status.FAILED, "not_dispatched", "预算在派发前已用尽", "preflight"
            )
        except (CapabilityError, ValueError) as e:
            return fail(Status.REJECTED, "invalid_request", str(e), "preflight")
        ext = {
            k: json.loads(row["correlation"])[k]
            for k in ("request_id", "mode", "session_id", "manifest_id", "generation")
        }
        if fresh and deadline <= monotonic():
            self.book.finish(row["id"], "denied")
            return fail(
                Status.FAILED, "not_dispatched", "预算在派发前已用尽", "preflight", ext
            )
        try:
            if not fresh:
                return self.read_request(row["id"], deadline)
            wire["remaining_ms"] = max(1, int((deadline - monotonic()) * 1000))
            try:
                reply = self.wire.exchange(
                    "POST",
                    "/requests",
                    body=wire,
                    headers={"Idempotency-Key": row["id"]},
                    deadline=deadline,
                )
            except NotSent:
                # Proof is scoped to THIS POST, not a later GET used for polling.
                self.book.finish(row["id"], "denied")
                return fail(
                    Status.FAILED,
                    "not_dispatched",
                    "未建立受信连接；未派发",
                    "preflight",
                    ext,
                )
            return self._receive(row, reply, deadline, posted=True)
        except Exception:  # noqa: BLE001 -- a post-dispatch fault is never permission to retry
            self.book.finish(row["id"], "unknown")
            return fail(
                Status.UNKNOWN,
                "outcome_unknown",
                "未获得匹配的回执；已阻止再次派发，请只读对账。",
                "execute",
                ext,
            )

    def get_trace(self, trace_id):
        self.current()
        row = self.book.request(trace_id, by_trace=True)
        code, data = self.wire.exchange(
            "GET", "/traces/" + trace_id, deadline=monotonic() + 3
        )
        if code in (404, 410):
            raise KeyError("运行证据不存在或已过期")
        if code != 200:
            raise Offline("无法获取已冻结的运行证据")
        trace = self.protocol.decode_trace(data, json.loads(row["correlation"]), trace_id)
        self.book.seal(row["id"], "trace", self.protocol.digest(data))
        return trace
