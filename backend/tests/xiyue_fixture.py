"""TEST ONLY: synthetic xy-eval/1 envelopes over loopback. Never imports product code."""

import json
import shutil
import ssl
import subprocess
from copy import deepcopy
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest
from app.adapters.xiyue.protocol import CORRELATION

FXFILE = Path(__file__).parent / "fixtures" / "xiyue" / "examples.json"
FX = json.loads(FXFILE.read_text(encoding="utf8"))
MSG = FX["valid_messages"]
CHAINS = {c["id"]: c for c in FX["chains"]}


@pytest.fixture(scope="session")
def certs(tmp_path_factory):
    """Disposable CA & TLS identities generated for this test run. No checked-in keys."""
    path = tmp_path_factory.mktemp("xy-contract-pki")
    openssl = shutil.which("openssl")
    assert openssl, "These contract tests require the local openssl executable"

    def run(*args):
        subprocess.run([openssl, *args], cwd=path, capture_output=True, check=True)

    for ca in ("ca", "foreign-ca"):
        run(
            "req",
            "-x509",
            "-new",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-nodes",
            "-sha256",
            "-days",
            "2",
            "-subj",
            "/CN=" + ca,
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-keyout",
            ca + ".key",
            "-out",
            ca + ".pem",
        )
    for idx, name in enumerate(
        ("server", "business", "model", "other-business", "foreign-model"), 100
    ):
        ca = "foreign-ca" if name == "foreign-model" else "ca"
        usage = "serverAuth" if name == "server" else "clientAuth"
        run(
            "req",
            "-new",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-nodes",
            "-subj",
            "/CN=" + name,
            "-keyout",
            name + ".key",
            "-out",
            name + ".csr",
        )
        (path / "extensions.cnf").write_text(
            "basicConstraints=CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage="
            + usage
            + "\n"
            + ("subjectAltName=IP:127.0.0.1\n" if name == "server" else "")
        )
        run(
            "x509",
            "-req",
            "-sha256",
            "-days",
            "2",
            "-in",
            name + ".csr",
            "-CA",
            ca + ".pem",
            "-CAkey",
            ca + ".key",
            "-set_serial",
            str(idx),
            "-extfile",
            "extensions.cnf",
            "-out",
            name + ".pem",
        )
    return path


class FixtureWire:
    def __init__(self, tmp, certs):
        self.tmp = tmp
        self.certs = certs
        self.file = tmp / "bindings.json"
        self.rows = []
        self.file.write_text("[]")
        self.manifests = {
            m: {**deepcopy(MSG["mf-" + m]), "runtime_id": "rkllm-sdk"}
            for m in ("business", "model")
        }
        self.caps = {m: deepcopy(MSG["caps-" + m]) for m in self.manifests}
        self.scenario = {"business": "business-off", "model": "model-only"}
        self.sessions = {}
        self.results = {}
        self.traces = {}
        self.controls = {}
        self.calls = []
        self.before = lambda method, path: None
        self.filter = lambda method, path, value: value
        self.posted = []
        self.url = None

    def save(self):
        temp = self.tmp / "bindings.new"
        temp.write_text(json.dumps(self.rows), encoding="utf8")
        temp.replace(self.file)

    def bind(self, pid, mode, *, cert=None):
        cert = cert or mode
        tid = uuid4().hex
        path = self.tmp / (tid + "-manifest.json")
        path.write_text(json.dumps(self.manifests[mode]), encoding="utf8")
        row = {
            "project_id": pid,
            "target_id": tid,
            "adapter": "xiyue." + mode,
            "name": "合同测试 · " + mode,
            "environment": "offline-fixture",
            "revision": "r1",
            "base_url": self.url,
            "manifest_file": str(path),
            "ca_file": str(self.certs / "ca.pem"),
            "cert_file": str(self.certs / (cert + ".pem")),
            "key_file": str(self.certs / (cert + ".key")),
            "suggested_timeout_ms": 8000,
        }
        self.rows.append(row)
        self.save()
        return row

    def handle(self, owner, method, route, body, headers):
        mode = owner.split("-")[-1]
        mf = self.manifests[mode]
        key = headers.get("Idempotency-Key")
        parts = route.strip("/").split("/")
        self.calls.append((owner, method, route))
        ident = parts[-1]
        early = self.before(method, route)
        if early:
            return early
        if method == "GET":
            if route == "/capabilities":
                return 200, self.caps[mode]
            if route == "/health":
                return 200, {**MSG["ready-" + mode], "manifest_id": mf["manifest_id"]}
            if route in ("/manifest", "/manifests/" + mf["manifest_id"]):
                return 200, mf
            table = {
                "controls": self.controls,
                "traces": self.traces,
                "requests": self.results,
            }.get(parts[0], {})
            val = table.get((owner, ident))
            return (200, val) if val else (404, MSG["foreign-id"])
        if method == "POST" and route == "/requests":
            assert (
                key == body["request_id"]
                and self.sessions[owner, body["session_id"]]["generation"]
                == body["generation"]
            )
            assert (owner, key) not in self.results, (
                "Adapter performed a second product POST"
            )
            self.posted.append(body)
            corr = {k: body[k] for k in CORRELATION}
            chain = CHAINS[self.scenario[mode]]
            trace = uuid4().hex if chain["trace"] else None
            result = {**MSG[chain["result"]], **corr, "trace_id": trace}
            self.results[owner, key] = result
            if trace:
                self.traces[owner, trace] = {
                    **MSG[chain["trace"]],
                    **corr,
                    "trace_id": trace,
                }
            return 200, result
        assert key and (owner, key) not in self.controls
        if route == "/sessions":
            assert body == {**MSG["create-" + mode], "manifest_id": mf["manifest_id"]}
            sid = uuid4().hex
            value = {
                **MSG["lease-" + mode],
                "session_id": sid,
                "manifest_id": mf["manifest_id"],
            }
            self.sessions[owner, sid] = value
            op, code = "create", 201
        else:
            assert body is None
            sid = parts[1]
            old = self.sessions.get((owner, sid))
            if old is None:
                return 404, MSG["foreign-id"]
            if headers.get("If-Match") != '"' + str(old["generation"]) + '"':
                return 412, MSG["bad-generation"]
            if method == "DELETE":
                del self.sessions[owner, sid]
                value = None
                op, code = "close", 204
            else:
                assert parts[-1] == "reset"
                value = {**old, "generation": old["generation"] + 1}
                self.sessions[owner, sid] = value
                op, code = "reset", 200
        self.controls[owner, key] = {
            **MSG["control-recovered"],
            "control_id": key,
            "operation": op,
            "mode": mode,
            "session": value,
        }
        return code, value


@pytest.fixture
def wire(tmp_path, certs, monkeypatch):
    rig = FixtureWire(tmp_path, certs)

    class Handler(BaseHTTPRequestHandler):
        # HTTP/1.0 deliberately exercises Connection: close and final-byte EOF.
        def service(self):
            owner = dict(x[0] for x in self.connection.getpeercert()["subject"])[
                "commonName"
            ]
            assert self.path.startswith("/eval/v1/")
            route = self.path[len("/eval/v1") :]
            size = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(size)) if size else None
            value = rig.handle(owner, self.command, route, body, self.headers)
            value = rig.filter(self.command, route, deepcopy(value))
            if value is None:
                return  # Deliberately lose the HTTP acknowledgement.
            code, obj = value
            raw = (
                json.dumps(obj, ensure_ascii=False).encode() if obj is not None else b""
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
        rig.url = f"https://127.0.0.1:{http.server_port}/eval/v1"
        thread = Thread(
            target=partial(http.serve_forever, poll_interval=0.02), daemon=True
        )
        thread.start()
        monkeypatch.setenv("AI_EVAL_XIYUE_BINDINGS", str(rig.file))
        monkeypatch.setenv("AI_EVAL_DB", str(tmp_path / "platform-test.sqlite"))
        try:
            yield rig
        finally:
            http.shutdown()
            thread.join(2)
