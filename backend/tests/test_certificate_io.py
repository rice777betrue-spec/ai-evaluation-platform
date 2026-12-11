"""Temporary real local helper IPC + TLS exchanges (no device/8112)."""

import json
import os
import re
import ssl
import subprocess
import sys
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest
from app.services.certificates import pki
from app.services.certificates import protocol as wire
from app.services.certificates.signer import LocalSigner
from app.services.certificates.transport import Transport
from test_certificate_lifecycle import Rig

ROOT = Path(__file__).resolve().parents[2]


def test_real_local_signer_ipc_idempotent(tmp_path):
    rig = Rig(tmp_path)
    policy = dict(rig.signer.policy)
    if os.name == "nt":
        text = subprocess.check_output(
            ["whoami", "/user", "/fo", "csv", "/nh"], text=True
        )
        policy["allowed_sids"] = [re.search(r"S-1-\d+(?:-\d+)+", text).group()]
    (tmp_path / "policy.json").write_text(json.dumps(policy), "utf-8")
    (tmp_path / "auth.key").write_bytes(os.urandom(32))
    address = (
        r"\\.\pipe\ai-eval-cert-" + uuid4().hex
        if os.name == "nt"
        else str(tmp_path / "helper.sock")
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("AI_EVAL_")}
    env.update(PYTHONPATH=str(ROOT / "backend"), PYTHONUTF8="1")
    with (tmp_path / "helper.log").open("w") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "app.services.certificates.signer",
                "--policy",
                str(tmp_path / "policy.json"),
                "--address",
                address,
                "--auth-file",
                str(tmp_path / "auth.key"),
                "--journal",
                str(tmp_path / "ipc-issued.sqlite"),
            ],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            client = LocalSigner(address, tmp_path / "auth.key")
            _, csr = pki.new_key_and_csr(rig.policies["business"])
            request = dict(
                deployment_id="fixture",
                slot_id="business",
                rotation_id="ipc-r1",
                candidate_generation=2,
                trust_generation=1,
                csr_pem=csr,
            )
            end = time.monotonic() + 15
            while True:
                try:
                    first = client.sign(request)
                    break
                except (
                    FileNotFoundError,
                    ConnectionRefusedError,
                    pki.CertificateError,
                ):
                    assert time.monotonic() < end and process.poll() is None, (
                        tmp_path / "helper.log"
                    ).read_text()
                    time.sleep(0.05)
            assert client.sign(request) == first
            assert "PRIVATE KEY" not in json.dumps(first)
            with pytest.raises(pki.CertificateError):
                client.sign({**request, "slot_id": "other"})
            with pytest.raises(pki.CertificateError):
                LocalSigner("127.0.0.1:9999", tmp_path / "auth.key")
        finally:
            process.terminate()
            process.wait(timeout=10)


@contextmanager
def tls_server(rig):
    key, csr = pki.new_key_and_csr(rig.policies["server"])
    cert = pki.issue(csr, rig.policies["server"], rig.issuer, rig.issuer_key)
    for name, value in [("tls-cert.pem", cert + rig.issuer), ("tls-key.pem", key)]:
        (rig.path / name).write_text(value, "ascii")
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append(self.path)
            if self.path == "/access/v1/status":
                code, value = rig.peer.request("GET", "/status")
            else:
                code, value = (
                    404,
                    dict(
                        wire_version="xy-cert/1",
                        kind="problem",
                        code="not_found",
                        retryable=False,
                    ),
                )
            body = wire.canonical(value)
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(rig.path / "tls-cert.pem", rig.path / "tls-key.pem")
    context.load_verify_locations(cadata=rig.root)
    context.verify_mode = ssl.CERT_REQUIRED
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield (
            "https://127.0.0.1:" + str(server.server_port) + "/access/v1",
            pki.fingerprint(pki.certs(cert)[0]),
            seen,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_real_loopback_mtls_pins_and_domain(tmp_path):
    rig = Rig(tmp_path)
    with tls_server(rig) as (url, pin, seen):
        transport = Transport(
            url, lambda: rig.materials["maintenance"], tmp_path, lambda: [pin]
        )
        assert transport.request("GET", "/status")[0] == 200
        with pytest.raises(pki.CertificateError):
            transport.request("GET", "/status", expected_server="a" * 64)
        with pytest.raises(pki.CertificateError):
            transport.request("POST", "/eval/v2/requests", {})
        assert seen == ["/access/v1/status"]
        bad = {**rig.materials["maintenance"], "key": rig.materials["model"]["key"]}
        with pytest.raises(ssl.SSLError):
            transport.request("GET", "/status", material=bad)
