"""Encrypted, project-scoped mTLS credentials; no secret read-back API."""

import json
import os
import secrets
import ssl
import subprocess
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import ExtendedKeyUsageOID
from app.core.db import db_url


def root():
    return Path(
        os.environ.get("AI_EVAL_CONNECTION_VAULT")
        or str(db_url().database) + ".credentials"
    )


def private_directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "nt":
        # Explicit DACL on this one service-owned directory; do not alter parent permissions.
        who = subprocess.check_output(["whoami"], text=True).strip()
        p = subprocess.run(
            [
                "icacls",
                str(path),
                "/inheritance:r",
                "/grant:r",
                who + ":(OI)(CI)F",
                "SYSTEM:(OI)(CI)F",
            ],
            capture_output=True,
        )
        if p.returncode:
            raise RuntimeError("无法保护凭据目录，请检查服务账户权限")
    else:
        path.chmod(0o700)


def initialize():
    p = root()
    if not p.exists():
        private_directory(p)
    for name, content in [
        ("master.key", Fernet.generate_key()),
        ("operator.key", secrets.token_urlsafe(40).encode()),
    ]:
        path = p / name
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(content)


def cipher():
    initialize()
    return Fernet((root() / "master.key").read_bytes())


def protect(pid, payload):
    return (
        cipher()
        .encrypt(
            json.dumps(
                {"project": pid, "material": payload}, ensure_ascii=True
            ).encode()
        )
        .decode()
    )


def unprotect(pid, encrypted):
    # Read paths must never create a replacement key if a vault is lost.
    path = root() / "master.key"
    if not path.is_file():
        raise ValueError("凭据库不可用；请联系管理员恢复备份")
    value = json.loads(Fernet(path.read_bytes()).decrypt(encrypted.encode()))
    if value["project"] != pid:
        raise ValueError("凭据所属项目不符")
    return value["material"]


def reveal(row):
    from app.services.certificates import managed
    if managed.reference(row):
        return managed.resolve(row)['material']
    return unprotect(row.project_id,row.encrypted)


def operator_valid(value):
    initialize()
    return isinstance(value, str) and secrets.compare_digest(
        value, (root() / "operator.key").read_text("ascii")
    )


def validate_mtls(ca, cert, key):
    try:
        if not all(
            isinstance(x, str) and 1 <= len(x) <= 65536 for x in (ca, cert, key)
        ):
            raise ValueError()
        leaf = x509.load_pem_x509_certificate(cert.encode())
        authorities = x509.load_pem_x509_certificates(ca.encode())
        private = serialization.load_pem_private_key(key.encode(), password=None)
        public = lambda k: k.public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        if not authorities or public(private.public_key()) != public(leaf.public_key()):
            raise ValueError()
        now = datetime.now(timezone.utc)
        if not leaf.not_valid_before_utc <= now < leaf.not_valid_after_utc:
            raise ValueError()
        eku = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        if ExtendedKeyUsageOID.CLIENT_AUTH not in eku:
            raise ValueError()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_verify_locations(cadata=ca)
        return {
            "fingerprint": sha256(
                leaf.public_bytes(serialization.Encoding.DER)
            ).hexdigest(),
            "expires_at": leaf.not_valid_after_utc.isoformat(),
            "authentication": "mTLS",
        }
    except Exception:
        raise ValueError(
            "证书无效、已过期、非客户端证书或与私钥不匹配；请检查 PEM 文件。"
        ) from None


def context(row):
    data = reveal(row)
    validate_mtls(data["ca"], data["cert"], data["key"])
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cadata=data["ca"])
    # SSL requires file paths for the leaf/key. Files exist only in the protected
    # directory while loading the context, and are removed before network I/O.
    with TemporaryDirectory(dir=root(), prefix="load-") as d:
        p = Path(d)
        for name, value in [("cert.pem", data["cert"].rstrip() + "\n" + data.get("issuer_chain", "")), ("key.pem", data["key"])]:
            fd = os.open(p / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(value)
        ctx.load_cert_chain(p / "cert.pem", p / "key.pem", password=lambda: "")
    return ctx
