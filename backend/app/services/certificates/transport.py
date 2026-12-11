"""Fresh bounded mTLS handshakes for renewal, no proxy/redirect/HTTP retry."""

import os
import ssl
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from socket import SHUT_RDWR
from tempfile import TemporaryDirectory
from threading import Timer
from time import monotonic
from urllib.parse import urlsplit

from app.adapters.xiyue.transport import connect_tls, remaining

from . import pki
from . import protocol as wire


class Uncertain(RuntimeError):
    """Only original rotation query can resolve the durable peer operation."""


def tls_context(material, private_dir):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cadata=material["ca"])
    with TemporaryDirectory(dir=private_dir, prefix="cert-load-") as directory:
        files = []
        for name, value in [
            (
                "cert",
                material["cert"].rstrip() + "\n" + material.get("issuer_chain", ""),
            ),
            ("key", material["key"]),
        ]:
            path = Path(directory) / name
            with os.fdopen(
                os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                "w",
                encoding="ascii",
            ) as stream:
                stream.write(value)
            files.append(path)
        ctx.load_cert_chain(*files, password=lambda: "")
    return ctx


class Transport:
    def __init__(self, base_url, credential, private_dir, server_pins):
        u = urlsplit(base_url)
        pki.require(
            u.scheme == "https"
            and u.hostname
            and u.path == "/access/v1"
            and not (u.username or u.password or u.query or u.fragment),
            "invalid enrolled management address",
        )
        self.url, self.credential, self.private_dir, self.server_pins = (
            u,
            credential,
            private_dir,
            server_pins,
        )

    def request(self, method, path, body=None, *, material=None, expected_server=None):
        wire.route(method, path)
        if body is not None:
            wire.checked(body)
        raw = wire.canonical(body) if body is not None else None
        pki.require(raw is None or len(raw) <= wire.MAX_BYTES)
        # Fresh context means proof never reuses a session from the previous generation.
        ctx = tls_context(material or self.credential(), self.private_dir)
        end = monotonic() + 4
        conn = HTTPSConnection(self.url.hostname, self.url.port or 443, context=ctx)
        timer = None
        try:
            conn.sock = sock = connect_tls(
                ctx, self.url.hostname, self.url.port or 443, end
            )
            peer_pin = sha256(sock.getpeercert(binary_form=True)).hexdigest()
            pins = {expected_server} if expected_server else set(self.server_pins())
            pki.require(
                peer_pin in pins, "server credential outside enrolled generations"
            )

            def interrupt():
                try:
                    sock.shutdown(SHUT_RDWR)
                except OSError:
                    pass

            sock.settimeout(remaining(end))
            timer = Timer(remaining(end), interrupt)
            timer.daemon = True
            timer.start()
            conn.request(
                method,
                "/access/v1" + path,
                body=raw,
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                    **({"Content-Type": "application/json"} if raw is not None else {}),
                },
            )
            response = conn.getresponse()
            pki.require(
                response.getheader("Content-Type", "").split(";")[0].strip().lower()
                == "application/json"
            )
            pki.require(
                response.getheader("Content-Encoding", "identity").lower() == "identity"
            )
            data = response.read(wire.MAX_BYTES + 1)
            remaining(end)
            value = wire.checked(wire.loads(data))
            return response.status, value
        except (OSError, HTTPException, TimeoutError):
            raise Uncertain(
                "certificate management receipt unavailable; query original rotation"
            ) from None
        finally:
            if timer:
                timer.cancel()
            conn.close()
