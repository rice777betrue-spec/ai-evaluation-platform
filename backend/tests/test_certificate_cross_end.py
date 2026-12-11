"""Cross-end genuine mTLS/SQLite with fixture-only identities and no evaluation."""

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.services.certificates import protocol as wire
from app.services.certificates.coordinator import Coordinator
from app.services.certificates.runtime import DeploymentTransport
from app.services.certificates.signer import Signer
from app.services.certificates.store import Store
from app.services.certificates.transport import Uncertain
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

DEVICE_SOURCE = Path(
    os.environ.get("CERT_DEVICE_SOURCE", "E:/codexrk3588小夜灯/cert-renewal-device")
)


def components(d, path):
    now = datetime.now(timezone.utc)
    issuer_key = ec.generate_private_key(ec.SECP256R1())
    issuer = (
        x509.CertificateBuilder()
        .subject_name(
            x509.Name(
                [x509.NameAttribute(NameOID.COMMON_NAME, "OFFLINE CROSS-END ISSUER")]
            )
        )
        .issuer_name(d.pki.ca.subject)
        .public_key(issuer_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=180))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False),
            True,
        )
        .sign(d.pki.ca_key, hashes.SHA256())
    )
    for name, value in [
        ("issuer.pem", issuer.public_bytes(serialization.Encoding.PEM)),
        (
            "issuer.key",
            issuer_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        ),
        ("root.pem", d.ca.encode()),
    ]:
        (path / name).write_bytes(value)
    cipher = Fernet(Fernet.generate_key())

    def protect(project, value):
        return cipher.encrypt(
            wire.canonical(dict(project=project, material=value))
        ).decode()

    def reveal(project, value):
        data = json.loads(cipher.decrypt(value.encode()))
        assert data["project"] == project
        return data["material"]

    store = Store(path / "platform-lifecycle.sqlite", protect, reveal, create=True)
    slots = {}
    for slot in d.slots:
        role = slot["role"]
        policy = {k: slot[k] for k in ("role", "subject_cn", "san_dns", "san_ips")}
        policy.update(deployment_id=d.deployment_id, slot_id=slot["slot_id"])
        material = {
            k: d.materials[role][k]
            for k in ("cert", "ca", "issuer_chain", "issuer_trust")
        }
        material["key"] = None if role == "server" else d.materials[role]["key"]
        store.enroll(role, "fixture-project", slot["scope"], policy, material, None)
        store.activate_enrollment(role)
        slots[role] = dict(
            policy=policy,
            trust_generation=1,
            initial_generation=1,
            issuer="cross-issuer",
        )
    signer = Signer(
        dict(
            deployment_id=d.deployment_id,
            slots=slots,
            issuers={
                "cross-issuer": dict(
                    certificate_file=str(path / "issuer.pem"),
                    key_file=str(path / "issuer.key"),
                    chain_file=str(path / "issuer.pem"),
                    root_file=str(path / "root.pem"),
                )
            },
        ),
        path / "issuer-journal.sqlite",
    )
    transport = DeploymentTransport(
        store,
        {
            d.deployment_id: dict(
                base_url=d.base_url + "/access/v1",
                maintenance="maintenance",
                server="server",
            )
        },
        path,
    )
    transport.selected = d.deployment_id
    return store, signer, transport, Coordinator(store, transport, signer)


def test_cross_end_two_rounds_all_roles(tmp_path):
    assert DEVICE_SOURCE.is_dir(), (
        "device candidate source required; no network fallback"
    )
    sys.path.insert(0, str(DEVICE_SOURCE))
    from eval_api.test_cert_service_fixture import OfflineDevice

    async def run():
        async with OfflineDevice() as d:
            store, signer, transport, coordinator = components(d, tmp_path)
            endpoints = dict(d.service.endpoints)
            anchors = {
                e["id"]: (e["scope"], e["anchor"]) for e in store.list_enrollments()
            }
            for iteration in (1, 2):
                for role in ("maintenance", "server", "model", "business"):
                    for _ in range(6):
                        outcome = await asyncio.to_thread(coordinator.advance, role)
                        if outcome == "done":
                            break
                        assert outcome == "pending"
                        await d.service.resume()
                    assert outcome == "done"
                    assert store.enrollment(role)["active"] == iteration + 1
            status = await asyncio.to_thread(transport.request, "GET", "/status")
            assert status[0] == 200 and all(
                s["generation"] == 3 for s in status[1]["slots"]
            )
            assert d.evaluation_calls == 0 and d.service.endpoints == endpoints
            assert {
                e["id"]: (e["scope"], e["anchor"]) for e in store.list_enrollments()
            } == anchors
            with store.tx() as db:
                assert (
                    db.execute(
                        "SELECT count(*) FROM rotations WHERE phase='done'"
                    ).fetchone()[0]
                    == 8
                )
                assert (
                    db.execute(
                        "SELECT count(*) FROM generations WHERE state='retired' AND encrypted IS NOT NULL"
                    ).fetchone()[0]
                    == 0
                )
            return dict(
                fixture_only=True,
                device_connected=False,
                roles=4,
                rounds=2,
                rotations=8,
                evaluation_calls=0,
                intermediate_chain_verified=True,
                scope_and_anchors_unchanged=True,
            )

    result = asyncio.run(run())
    out = Path(__file__).resolve().parents[3] / "evidence/cross-end-loopback.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")


@pytest.mark.parametrize("lost", ["prepare", "commit", "proof", "confirm", "retire"])
def test_cross_end_lost_receipt_resume_without_new_rotation(tmp_path, lost):
    sys.path.insert(0, str(DEVICE_SOURCE))
    from eval_api.test_cert_service_fixture import OfflineDevice

    async def run():
        async with OfflineDevice() as d:
            store, signer, transport, coordinator = components(d, tmp_path)
            original = transport.request
            dropped = [False]
            calls = []

            def request(method, path, body=None, **kw):
                value = original(method, path, body, **kw)
                calls.append((method, path))
                if not dropped[0] and (
                    (lost == "prepare" and path == "/rotations")
                    or path.endswith("/" + lost)
                ):
                    dropped[0] = True
                    raise Uncertain("offline transport lost already-received response")
                return value

            transport.request = request
            done = False
            for _ in range(10):
                try:
                    done = (
                        await asyncio.to_thread(coordinator.advance, "model") == "done"
                    )
                except Uncertain:
                    coordinator = Coordinator(store, transport, signer)
                if done:
                    break
                await d.service.resume()
            assert done and dropped[0]
            assert (
                d.service.db.execute("SELECT count(*) FROM cert_rotations").fetchone()[
                    0
                ]
                == 1
            )
            with store.tx() as db:
                assert db.execute("SELECT count(*) FROM rotations").fetchone()[0] == 1
            assert (
                len(
                    [
                        1
                        for method, path in calls
                        if method == "POST" and path.endswith("/commit")
                    ]
                )
                == 1
            )
            assert (
                len(
                    [
                        1
                        for method, path in calls
                        if method == "POST" and path == "/rotations"
                    ]
                )
                == 1
            )
            assert d.evaluation_calls == 0

    asyncio.run(run())


def test_cross_end_recovering_activation_preserves_original_id(tmp_path):
    import sqlite3
    from unittest.mock import patch

    sys.path.insert(0, str(DEVICE_SOURCE))
    from eval_api.test_cert_service_fixture import OfflineDevice

    async def run():
        async with OfflineDevice() as d:
            store, signer, transport, coordinator = components(d, tmp_path)
            with patch.object(
                d.service.auth,
                "commit",
                side_effect=sqlite3.OperationalError("offline fault"),
            ):
                assert (
                    await asyncio.to_thread(coordinator.advance, "model") == "pending"
                )
                await d.service.resume()
                assert (
                    await asyncio.to_thread(coordinator.advance, "model") == "pending"
                )
                code, value = await asyncio.to_thread(
                    transport.request, "GET", "/status"
                )
                assert code == 503 and value["code"] == "not_ready"
                with store.tx() as db:
                    job = db.execute("SELECT id,phase FROM rotations").fetchone()
                    original_id = job["id"]
                    assert job["phase"] == "commit_sent"
                assert store.enrollment("model")["active"] == 1
            await d.service.resume()
            for _ in range(5):
                result = await asyncio.to_thread(coordinator.advance, "model")
                if result == "done":
                    break
                await d.service.resume()
            assert result == "done"
            with store.tx() as db:
                assert [
                    (r["id"], r["phase"])
                    for r in db.execute("SELECT id,phase FROM rotations")
                ] == [(original_id, "done")]
            assert d.evaluation_calls == 0

    asyncio.run(run())
