"""Operator-owned bindings. There is deliberately no HTTP API for adding endpoints or secrets."""

import os
import re
import ssl
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

from app.adapters.contract import CapabilityError

from . import KEYS
from .protocol import checked, claim, digest, loads


class BindingError(CapabilityError):
    pass


@dataclass(frozen=True)
class Binding:
    project_id: str
    target_id: str
    adapter: str
    name: str
    environment: str
    revision: str
    base_url: str = field(repr=False)
    ca_file: str = field(repr=False)
    cert_file: str = field(repr=False)
    key_file: str = field(repr=False)
    identity: str = field(repr=False)
    ca_digest: str = field(repr=False)
    stamp: str = field(repr=False)
    manifest: dict = field(repr=False)
    suggested_timeout_ms: int | None = None
    credential_id: str | None = None
    window_id: str | None = None
    profile: dict | None = field(default=None, repr=False)

    @property
    def resident(self):
        return urlsplit(self.base_url).path == '/eval/v2'

    @property
    def mode(self):
        return self.adapter.split(".")[1]

    @property
    def owner(self):
        return self.project_id + ":" + self.target_id

    def snapshot(self):
        value = {
            "revision": self.revision,
            "environment": self.environment,
            "binding_stamp": self.stamp,
            "manifest": self.manifest,
        }
        if self.resident:
            value.update(wire_version='xy-eval/2', profile=self.profile)
        return value


FIELDS = {
    "project_id",
    "target_id",
    "adapter",
    "name",
    "environment",
    "revision",
    "base_url",
    "ca_file",
    "cert_file",
    "key_file",
    "manifest_file",
}


def approved_runtime(name):
    # Operator declaration, in addition to an exact, loaded manifest. Fixture and
    # unknown runtimes are not publishable even if listed in the environment.
    approved = {
        "rkllm-sdk",
        *os.environ.get("AI_EVAL_XIYUE_RUNTIME_IDS", "").split(","),
    }
    return name in {x.strip() for x in approved if x.strip()} and name.lower() not in {
        "sdk-double",
        "pipe-double",
        "fixture-runtime",
        "unknown",
        "unverified",
        "mock",
    }


def leaf_identity(file):
    pem = (
        Path(file).read_text("ascii").split("-----END CERTIFICATE-----", 1)[0]
        + "-----END CERTIFICATE-----"
    )
    return sha256(ssl.PEM_cert_to_DER_cert(pem.strip())).hexdigest()


def catalogue():
    config = os.environ.get("AI_EVAL_XIYUE_BINDINGS")
    if not config:
        return []
    try:
        path = Path(config)
        claim(path.is_absolute())
        raw = loads(path.read_bytes())
        claim(type(raw) is list and len(raw) <= 128)
        targets, identities, result = set(), set(), []
        for row in raw:
            claim(
                type(row) is dict
                and set(row) - {"suggested_timeout_ms"} == FIELDS
                and all(isinstance(row[k], str) and row[k].strip() for k in FIELDS)
            )
            if "suggested_timeout_ms" in row:
                from app.core.limits import MAX_TIMEOUT

                claim(
                    type(row["suggested_timeout_ms"]) is int
                    and 1 <= row["suggested_timeout_ms"] <= MAX_TIMEOUT
                )
            for k in ("project_id", "target_id"):
                claim(re.fullmatch("[a-f0-9]{32}", row[k]))
            for k in ("environment", "revision"):
                checked(row[k], "id")
            claim(row["adapter"] in KEYS and len(row["name"]) <= 120)
            url = urlsplit(row["base_url"])
            claim(
                url.scheme == "https"
                and url.hostname
                and url.path == "/eval/v1"
                and not (
                    url.username is not None
                    or url.password is not None
                    or url.query
                    or url.fragment
                    or any(x in row["base_url"] for x in ("%", "?", "#", "\\"))
                    or any(ord(c) <= 32 or ord(c) > 126 for c in row["base_url"])
                )
            )
            claim(url.port is None or 1 <= url.port <= 65535)
            props = dict(row)
            for k in ("manifest_file", "cert_file", "key_file", "ca_file"):
                props[k] = str((path.parent / row[k]).resolve(strict=True))
            manifest = checked(
                loads(Path(props.pop("manifest_file")).read_bytes()), "manifest"
            )
            claim(
                manifest["mode"] == row["adapter"].split(".")[1]
                and manifest["load_verified"] is True
            )
            claim(approved_runtime(manifest["runtime_id"]))
            # Identify the actual leaf, not its filename (aliases must not cross bindings).
            ident = leaf_identity(props["cert_file"])
            ca_digest = sha256(Path(props["ca_file"]).read_bytes()).hexdigest()
            claim(row["target_id"] not in targets and ident not in identities)
            identities.add(ident)
            targets.add(row["target_id"])
            stamp = digest(
                [
                    row["project_id"],
                    row["target_id"],
                    row["adapter"],
                    row["environment"],
                    row["revision"],
                    row["base_url"],
                    ident,
                    ca_digest,
                    row.get("suggested_timeout_ms"),
                    manifest,
                ]
            )
            result.append(
                Binding(
                    **props,
                    identity=ident,
                    ca_digest=ca_digest,
                    stamp=stamp,
                    manifest=manifest,
                )
            )
        return result
    except (ValueError, TypeError, KeyError, OSError, RecursionError):
        raise BindingError(
            "小夜灯绑定文件无效，请管理员核对清单和独立客户端证书。"
        ) from None


def resolve(project_id, target_id, adapter):
    from app.services.connections import binding
    managed = binding(project_id, target_id, adapter)
    if managed is not None: return managed
    for b in catalogue():
        if (b.project_id, b.target_id, b.adapter) == (project_id, target_id, adapter):
            return b
    raise BindingError("本项目没有这个已授权的小夜灯绑定。")
