"""Explicit, signed one-time enrollment installer (not an HTTP endpoint).

Call only in a separately approved migration. The authority public key must have
been pinned out of band; neither a business leaf nor the online issuer may choose
it. Input material is supplied locally, never included in a public plan.
"""

import base64
from datetime import datetime
from hashlib import sha256

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app import models as m

from . import pki
from . import protocol as wire


def verify(plan, signature, authority_public_pem, *, now=None):
    pki.require(set(plan) == {"kind", "version", "plan_id", "expires_at", "entries"})
    pki.require(plan["kind"] == "certificate-enrollment" and plan["version"] == 1)
    pki.require((now or pki.utcnow()) < datetime.fromisoformat(plan["expires_at"]))
    key = serialization.load_pem_public_key(authority_public_pem.encode())
    pki.require(
        isinstance(key, ec.EllipticCurvePublicKey)
        and isinstance(key.curve, ec.SECP256R1)
    )
    try:
        key.verify(
            base64.b64decode(signature, validate=True),
            wire.canonical(plan),
            ec.ECDSA(hashes.SHA256()),
        )
    except (ValueError, InvalidSignature):
        raise pki.CertificateError("enrollment signature rejected") from None
    pki.require(
        plan["entries"]
        and len({e["id"] for e in plan["entries"]}) == len(plan["entries"])
    )
    return sha256(wire.canonical(plan)).hexdigest()


def install(db, store, plan, signature, authority_public_pem, materials):
    digest = verify(plan, signature, authority_public_pem, now=store.clock())
    from sqlalchemy import select

    from app.services import connection_vault as vault
    from app.services.certificates import managed

    for entry in plan["entries"]:
        pki.require(
            set(entry)
            == {
                "id",
                "project",
                "scope",
                "policy",
                "anchor",
                "generation",
                "trust",
                "public_sha256",
            }
        )
        material = materials[entry["id"]]
        public_material = {k: v for k, v in material.items() if k != "key"}
        pki.require(
            sha256(wire.canonical(public_material)).hexdigest()
            == entry["public_sha256"]
        )
        policy = {**entry["policy"], "enrollment_plan": digest}
        row = None
        if policy["role"] in ("model", "business"):
            row = db.get(m.ConnectionCredential, policy["credential_id"])
            pki.require(row is not None and row.project_id == entry["project"])
            anchor = {
                "identity": row.public["fingerprint"],
                "ca_digest": row.public["ca_digest"],
            }
            pki.require(anchor == entry["anchor"])
            links = list(
                db.scalars(
                    select(m.ProductConnection).where(
                        m.ProductConnection.credential_id == row.id
                    )
                )
            )
            pki.require(len(links) == 1)
            connection = links[0]
            target = db.get(m.Target, connection.target_id)
            pki.require(
                entry["scope"]
                == dict(
                    project_id=row.project_id,
                    target_id=target.id,
                    binding_id=target.id,
                    mode=target.adapter.split(".")[1],
                    environment=connection.config["environment"],
                )
            )
            pki.require(
                connection.config["base_url"] == policy["base_url"]
                and policy["base_url"].endswith("/eval/v2")
            )
            pki.require(
                not managed.reference(row) or managed.reference(row) == entry["id"]
            )
        with store.tx() as book:
            exists = book.execute(
                "SELECT 1 FROM enrollments WHERE id=?", (entry["id"],)
            ).fetchone()
        if row is not None and managed.reference(row):
            pki.require(
                exists,
                "managed state missing; signed initial plan cannot reset generations",
            )
        if not exists:
            store.enroll(
                entry["id"],
                entry["project"],
                entry["scope"],
                policy,
                material,
                entry["anchor"],
                generation=entry["generation"],
                trust=entry["trust"],
            )
        else:
            previous = store.enrollment(entry["id"])
            pki.require(
                previous["policy"] == policy
                and previous["scope"] == entry["scope"]
                and previous["state"] in ("installing", "active"),
                "enrollment conflicts with installed or revoked identity",
            )
        if row is not None and not managed.reference(row):
            # The only change to the main DB: remove old private material and install
            # a fail-closed reference. Original credential ID/pin/CA and project stay.
            row.encrypted = vault.protect(
                row.project_id, {"managed_enrollment": entry["id"]}
            )
            row.public = {**row.public, "renewal_enrollment": entry["id"]}
            db.commit()
        if store.enrollment(entry["id"])["state"] == "installing":
            store.activate_enrollment(entry["id"])
    return {"installed": len(plan["entries"]), "plan_sha256": digest}
