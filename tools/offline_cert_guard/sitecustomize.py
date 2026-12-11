"""Only loaded by the explicit offline test runner; never a production module."""

import ipaddress
import os
import socket

if os.environ.get("CERT_OFFLINE_LOOPBACK_ONLY") == "1":

    def local(host):
        if host in ("localhost", b"localhost"):
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    _connect = socket.socket.connect
    _connect_ex = socket.socket.connect_ex
    _bind = socket.socket.bind
    _resolve = socket.getaddrinfo

    def check(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not local(address[0]):
            raise RuntimeError("offline test denied non-loopback socket")

    def connect(sock, address):
        check(sock, address)
        return _connect(sock, address)

    def connect_ex(sock, address):
        check(sock, address)
        return _connect_ex(sock, address)

    def bind(sock, address):
        check(sock, address)
        return _bind(sock, address)

    def resolve(host, *args, **kwargs):
        if not local(host):
            raise RuntimeError("offline test denied non-loopback DNS")
        return _resolve(host, *args, **kwargs)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.socket.bind = bind
    socket.getaddrinfo = resolve
