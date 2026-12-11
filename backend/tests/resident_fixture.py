"""Synthetic loopback mTLS contract server. Never a real product result."""

import json
import ssl
from copy import deepcopy
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest
from app.adapters.xiyue import protocol_v2 as p
from xiyue_fixture import certs as certs  # noqa: F401

MSG = json.loads(
    (Path(__file__).parent / "fixtures/xiyue/examples-v2.json").read_text(
        encoding="utf8"
    )
)["valid_messages"]


class ResidentFixture:
    def __init__(self):
        self.calls = []
        self.sessions = {}
        self.controls = {}
        self.results = {}
        self.traces = {}
        self.posted = []
        self.pending = False
        self.resource_unknown = False
        self.busy = False
        self.manifests = {
            m: {**deepcopy(MSG["mf-" + m]), "runtime_id": "rkllm-sdk"}
            for m in ["model", "business"]
        }
        self.profiles = {
            m: deepcopy(MSG["profile-" + m]) for m in ["model", "business"]
        }
        self.caps = {m: deepcopy(MSG["caps-" + m]) for m in ["model", "business"]}
        self.filter = lambda method, path, value: value

    def handle(self, owner, method, route, body, headers):
        mode = owner.split("-")[-1]
        mf = self.manifests[mode]
        key = headers.get("Idempotency-Key")
        self.calls.append((owner, method, route))
        parts = route.strip("/").split("/")
        if method == "GET":
            if route == "/capabilities":
                return 200, self.caps[mode]
            if route == "/health":
                return 200, {
                    **MSG["ready-" + mode],
                    "manifest_id": mf["manifest_id"],
                    "resource_state": "busy" if self.busy else "idle",
                }
            if route == "/profile":
                return 200, self.profiles[mode]
            if route in ("/manifest", "/manifests/" + mf["manifest_id"]):
                return 200, mf
            table = {
                "requests": self.results,
                "controls": self.controls,
                "traces": self.traces,
            }.get(parts[0], {})
            value = table.get((owner, parts[-1]))
            if parts[0] == "requests" and value and self.pending:
                return 202, {
                    k: value[k]
                    for k in [
                        "wire_version",
                        "spec_version",
                        "mode",
                        *p.CORRELATION[2:],
                    ]
                } | {"kind": "pending", "state": "dispatched"}
            return (200, value) if value else (404, MSG["foreign-id"])
        if route.endswith("/cancel"):
            assert method == "POST"
            rid = parts[1]
            p.checked(body, "cancel_request")
            result = self.results[owner, rid]
            assert headers.get("If-Match") == f'"{result["generation"]}"'
            assert (
                result["session_id"] == body["session_id"]
                and result["manifest_id"] == body["manifest_id"]
            )
            if self.pending:
                self.pending = False
                result.update(
                    status="failed",
                    error={
                        "code": "cancelled",
                        "message": "synthetic cancellation",
                        "phase": "execute",
                    },
                )
            control = {
                **MSG["cancel-completed"],
                "control_id": key,
                "request_id": rid,
                "mode": mode,
            }
            assert (owner, key) not in self.controls
            self.controls[owner, key] = control
            return 200, control
        if route == "/requests":
            p.checked(body, "execute")
            assert key == body["request_id"] and (owner, key) not in self.results
            if self.busy:
                return 409, {
                    **MSG["foreign-id"],
                    "code": "resource_busy",
                    "dispatch": "not_dispatched",
                }
            session = self.sessions[owner, body["session_id"]]
            assert session["generation"] == body["generation"]
            self.posted.append(deepcopy(body))
            prefix = "model-only" if mode == "model" else "business-off"
            corr = {k: body[k] for k in p.CORRELATION}
            trace_id = uuid4().hex
            result = {**deepcopy(MSG[prefix + "-result"]), **corr, "trace_id": trace_id}
            effective = p.expected_config(mf, body["config"])
            result.update(
                effective_parameters=effective[1], effective_config_sha256=effective[2]
            )
            if self.resource_unknown:
                result.update(
                    status="unknown",
                    resource_state="unknown",
                    error={
                        "code": "cleanup_failed",
                        "message": "synthetic recovery uncertainty",
                        "phase": "execute",
                    },
                )
            trace = {**deepcopy(MSG[prefix + "-trace"]), **corr, "trace_id": trace_id}
            self.results[owner, key] = result
            self.traces[owner, trace_id] = trace
            if self.pending:
                return 202, {
                    **corr,
                    "wire_version": p.WIRE,
                    "kind": "pending",
                    "state": "dispatched",
                }
            return 200, result
        assert key and (owner, key) not in self.controls
        if route == "/sessions":
            p.checked(body, "create_session")
            assert body["manifest_id"] == mf["manifest_id"]
            sid = uuid4().hex
            value = {
                **MSG["lease-" + mode],
                "session_id": sid,
                "manifest_id": mf["manifest_id"],
            }
            self.sessions[owner, sid] = value
            op = "create"
            code = 201
        else:
            sid = parts[1]
            old = self.sessions[owner, sid]
            assert headers.get("If-Match") == f'"{old["generation"]}"'
            if method == "DELETE":
                del self.sessions[owner, sid]
                value = None
                op = "close"
                code = 204
            else:
                value = {**old, "generation": old["generation"] + 1}
                self.sessions[owner, sid] = value
                op = "reset"
                code = 200
        self.controls[owner, key] = dict(
            wire_version=p.WIRE,
            kind="control",
            control_id=key,
            operation=op,
            mode=mode,
            state="completed",
            session=value,
            error=None,
            request_id=None,
            resource_state=None,
        )
        return code, value


@pytest.fixture
def resident_wire(certs):
    rig = ResidentFixture()

    class Handler(BaseHTTPRequestHandler):
        def service(self):
            owner = dict(x[0] for x in self.connection.getpeercert()["subject"])[
                "commonName"
            ]
            assert self.path.startswith("/eval/v2/")
            route = self.path[len("/eval/v2") :]
            size = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(size)) if size else None
            value = rig.filter(
                self.command,
                route,
                deepcopy(rig.handle(owner, self.command, route, body, self.headers)),
            )
            if value is None:
                return
            code, data = value
            raw = (
                json.dumps(data, ensure_ascii=False).encode()
                if data is not None
                else b""
            )
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass

        do_GET = do_POST = do_DELETE = service

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_verify_locations(str(certs / "ca.pem"))
        ctx.load_cert_chain(str(certs / "server.pem"), str(certs / "server.key"))
        http.socket = ctx.wrap_socket(http.socket, server_side=True)
        rig.url = f"https://127.0.0.1:{http.server_port}/eval/v2"
        thread = Thread(
            target=partial(http.serve_forever, poll_interval=0.02), daemon=True
        )
        thread.start()
        try:
            yield rig
        finally:
            http.shutdown()
            thread.join(2)
