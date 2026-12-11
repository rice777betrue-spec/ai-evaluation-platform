"""One bounded HTTPS exchange, with no proxy, redirects or automatic retry."""

import json
import socket
import ssl
from contextlib import closing
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
from pathlib import Path
from queue import Empty, Queue
from socket import SHUT_RDWR
from threading import BoundedSemaphore, Lock, Thread, Timer
from time import monotonic
from urllib.parse import urlsplit

from .bindings import leaf_identity, BindingError
from .protocol import MAX_BYTES, claim, loads


class Offline(RuntimeError):
    pass


class NotSent(Offline):
    """TLS/setup failed before the first HTTP request byte was handed to the socket."""


def remaining(deadline):
    left = deadline - monotonic()
    if left <= 0:
        raise TimeoutError("小夜灯请求预算已用尽")
    return left


_DNS_SLOTS = BoundedSemaphore(4)


def addresses(host, port, end):
    # OS name resolution has no per-call timeout. Only DNS may outlive the caller;
    # neither TLS nor HTTP is initiated by a background thread.
    try:
        ip = ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
        return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (host, port))]
    if not _DNS_SLOTS.acquire(blocking=False):
        raise NotSent("测试地址解析繁忙；未派发")
    result = Queue(maxsize=1)

    def lookup():
        try:
            result.put(
                socket.getaddrinfo(
                    host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
                )
            )
        except (OSError, UnicodeError):
            result.put([])
        finally:
            _DNS_SLOTS.release()

    Thread(target=lookup, name="xiyue-test-dns", daemon=True).start()
    try:
        return result.get(timeout=remaining(end))
    except Empty:
        raise NotSent("测试地址解析超时；未派发") from None


def connect_tls(ctx, host, port, end):
    for family, kind, proto, _, address in addresses(host, port, end):
        with socket.socket(family, kind, proto) as sock:
            sock.settimeout(remaining(end))
            try:
                sock.connect(address)
            except OSError:
                continue  # No TLS identity or HTTP request has been sent.
            sock.settimeout(remaining(end))
            return ctx.wrap_socket(sock, server_hostname=host)
    raise NotSent("未能连接已批准的测试地址；未派发")


class Channel:
    def __init__(self, binding):
        self.b = binding
        self._context = None
        self._lock = Lock()

    def tls_context(self):
        with self._lock:
            # Managed credentials are checked and loaded for every new exchange.
            # In-flight sockets retain their snapshot; no request is replayed.
            if self.b.credential_id:
                from app.services.connections import credential_context
                return credential_context(self.b)
            if self._context is None:
                b = self.b
                if b.credential_id:
                    from app.services.connections import credential_context
                    self._context = credential_context(b)
                    return self._context
                ca = Path(b.ca_file).read_bytes()
                if (
                    sha256(ca).hexdigest() != b.ca_digest
                    or leaf_identity(b.cert_file) != b.identity
                ):
                    raise NotSent("测试证书已轮换；未派发")
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                ctx.load_verify_locations(cadata=ca.decode("ascii"))
                ctx.load_cert_chain(b.cert_file, b.key_file, password=lambda: "")
                if leaf_identity(b.cert_file) != b.identity:
                    raise NotSent("测试证书已轮换；未派发")
                self._context = ctx
            return self._context

    def exchange(self, method, route, *, body=None, headers=None, deadline):
        if self.b.resident:
            from app.services.resident_connections import check_exchange
            try:
                check_exchange(self.b, method, route)
            except (ValueError, BindingError) as exc:
                raise NotSent(str(exc)) from None
        if self.b.window_id:
            from app.services.connections import guard_exchange
            try:
                remaining_window = guard_exchange(self.b, method, route, body, headers)
                deadline = min(deadline, monotonic() + remaining_window)
            except (ValueError, BindingError) as exc:
                raise NotSent(str(exc)) from None
        raw = (
            None
            if body is None
            else json.dumps(
                body, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode()
        )
        if raw is not None:
            claim(len(raw) <= MAX_BYTES, "小夜灯请求太大")
        b = self.b
        url = urlsplit(b.base_url)
        conn = timer = None
        attempted = False
        try:
            ctx = self.tls_context()
            conn = HTTPSConnection(
                url.hostname,
                url.port or 443,
                timeout=min(3, remaining(deadline)),
                context=ctx,
            )
            sock = connect_tls(
                ctx, url.hostname, url.port or 443, min(deadline, monotonic() + 3)
            )
            conn.sock = sock

            # A socket's ordinary read timeout is per idle interval. Cut off a slow
            # headers/body stream at the absolute deadline too. No background POST.
            def interrupt():
                try:
                    sock.shutdown(SHUT_RDWR)
                except OSError:
                    pass

            sock.settimeout(remaining(deadline))
            timer = Timer(remaining(deadline), interrupt)
            timer.daemon = True
            timer.start()
            remaining(deadline)
            attempted = True
            conn.request(
                method,
                url.path + route,
                body=raw,
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    **(
                        {"Content-Type": "application/json; charset=utf-8"}
                        if raw is not None
                        else {}
                    ),
                    **(headers or {}),
                },
            )
            sock.settimeout(remaining(deadline))
            with closing(conn.getresponse()) as response:
                remaining(deadline)
                if response.status == 204:
                    return response.status, None
                claim(
                    response.getheader("Content-Type", "").split(";")[0].lower().strip()
                    == "application/json"
                )
                claim(
                    response.getheader("Content-Encoding", "identity").lower()
                    == "identity"
                )
                expected = response.length
                if expected is not None:
                    claim(0 <= expected <= MAX_BYTES)
                data = bytearray()
                while not response.isclosed() and (
                    expected is None or len(data) < expected
                ):
                    remaining(deadline)
                    piece = response.read1(min(16384, MAX_BYTES + 1 - len(data)))
                    if not piece:
                        break
                    data.extend(piece)
                    claim(len(data) <= MAX_BYTES)
                remaining(deadline)
                claim(expected is None or len(data) == expected, "小夜灯响应不完整")
                return response.status, loads(bytes(data))
        except (OSError, HTTPException):
            if not attempted:
                raise NotSent("未建立受信的测试连接；未派发") from None
            raise Offline("小夜灯连接未得到可核验回执") from None
        finally:
            if timer is not None:
                timer.cancel()
            if conn is not None:
                conn.close()
