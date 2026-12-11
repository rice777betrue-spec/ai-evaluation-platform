"""Read/write integration with the existing encrypted credential row.

The row's original public pin/CA remain the immutable BUSINESS anchor. Actual
TLS material and authentication generation live only in the protected store.
"""

import json
import sqlite3

from cryptography.fernet import Fernet, InvalidToken

from . import pki
from .store import Store


def store(*, create=False):
    from app.services import connection_vault as vault

    path = vault.root()
    # Never initialize replacement master keys while reading an enrolled identity.
    pki.require((path / "master.key").is_file(), "managed vault unavailable")
    cipher = Fernet((path / "master.key").read_bytes())

    def protect(project, value):
        return cipher.encrypt(
            json.dumps(
                {"project": project, "material": value}, ensure_ascii=True
            ).encode()
        ).decode()

    def reveal(project, value):
        decoded = json.loads(cipher.decrypt(value.encode()))
        pki.require(decoded["project"] == project)
        return decoded["material"]

    return Store(path / "cert-lifecycle.sqlite3", protect, reveal, create=create)


def reference(row):
    return row.public.get("renewal_enrollment")


def resolve(row, *, binding=None):
    ident = reference(row)
    pki.require(ident is not None)
    from app.services.connection_vault import unprotect

    payload = unprotect(row.project_id, row.encrypted)
    pki.require(
        payload == {"managed_enrollment": ident},
        "managed credential reference mismatch",
    )
    current = store().current(ident)
    pki.require(current["project"] == row.project_id)
    pki.require(current["policy"]["credential_id"] == row.id)
    pki.require(
        current["anchor"]
        == {"identity": row.public["fingerprint"], "ca_digest": row.public["ca_digest"]}
    )
    if binding is not None:
        pki.require(
            binding.resident
            and current["scope"]
            == dict(
                project_id=binding.project_id,
                target_id=binding.target_id,
                binding_id=binding.target_id,
                mode=binding.mode,
                environment=binding.environment,
            ),
            "credential scope mismatch",
        )
        pki.require(
            current["policy"]["base_url"] == binding.base_url,
            "credential address mismatch",
        )
    return current


def public(row):
    if not reference(row):
        return row.public
    try:
        e = store().enrollment(reference(row))
        pki.require(
            e["project"] == row.project_id and e["policy"]["credential_id"] == row.id
        )
        data = store().public(reference(row))
        if data["renewal"]["state"] in ("automatic", "renewing", "needs_attention"):
            resolve(row)
        from .runtime import scheduler_health

        scheduler = scheduler_health()
        data["renewal"]["scheduler_state"] = scheduler["state"]
        if scheduler["state"] not in ("running", "starting") and data["renewal"][
            "state"
        ] in ("automatic", "renewing"):
            data["renewal"]["state"] = "needs_attention"
            data["renewal"]["error"] = "renewal_worker_unavailable"
        # Private material is checked internally, never returned to the browser.
        return {**row.public, **data}
    except (OSError, ValueError, sqlite3.Error, KeyError, InvalidToken):
        return {
            **row.public,
            "renewal": {"state": "unavailable", "error": "managed_vault_unavailable"},
        }
