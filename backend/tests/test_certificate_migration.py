"""Offline migration and old-history compatibility using fresh SQLite only."""

import base64
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest
from app import models as m
from app.adapters.xiyue.bindings import BindingError
from app.adapters.xiyue.ledger import Ledger
from app.services import connection_vault as vault
from app.services import connections
from app.services import resident_connections as resident
from app.services.certificates import managed, pki
from app.services.certificates import protocol as wire
from app.services.certificates.enrollment import install
from app.services.certificates.store import Store
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from test_certificate_lifecycle import Coordinator, Peer, Rig


def scenario(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_EVAL_CONNECTION_VAULT", str(tmp_path / "isolated-vault"))
    monkeypatch.setenv("AI_EVAL_DB", str(tmp_path / "history.sqlite"))
    vault.initialize()
    rig = Rig(tmp_path)
    store = Store(
        tmp_path / "migration-store.sqlite",
        rig.protect,
        rig.reveal,
        clock=rig.clock,
        create=True,
    )
    monkeypatch.setattr(managed, "store", lambda **kw: store)
    engine = create_engine("sqlite:///" + str(tmp_path / "history.sqlite"))
    m.Base.metadata.create_all(engine)
    Session = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(connections, "Session", Session)
    db = Session()
    project = m.Project(
        id="fixture-project",
        name="original project",
        token_hash="original token hash",
        profile={"retain": "yes"},
    )
    target = m.Target(
        id="model", project_id=project.id, name="original target", adapter="xiyue.model"
    )
    material = rig.materials["model"]
    public = vault.validate_mtls(material["ca"], material["cert"], material["key"])
    public["ca_digest"] = sha256(material["ca"].encode()).hexdigest()
    row = m.ConnectionCredential(
        id="credential-id",
        project_id=project.id,
        name="original credential",
        kind="mtls",
        public=public,
        encrypted=vault.protect(project.id, material),
    )
    connection = m.ProductConnection(
        id="connection-id",
        project_id=project.id,
        target_id=target.id,
        credential_id=row.id,
        config=dict(
            base_url="https://127.0.0.1:5443/eval/v2",
            environment="offline",
            revision="original-revision",
        ),
        enabled=True,
    )
    dataset = m.Dataset(
        id="original-dataset", project_id=project.id, name="historical dataset"
    )
    db.add_all([project, target, row, connection, dataset])
    db.commit()
    before = resident.make_binding(db, connection, allow_unverified=True)
    policy = {
        **rig.policies["model"],
        "credential_id": row.id,
        "base_url": connection.config["base_url"],
    }
    plan = dict(
        kind="certificate-enrollment",
        version=1,
        plan_id="fixture-install",
        expires_at=(rig.clock() + timedelta(days=1)).isoformat(),
        entries=[
            dict(
                id="model",
                project=project.id,
                scope=dict(
                    project_id=project.id,
                    target_id="model",
                    binding_id="model",
                    mode="model",
                    environment="offline",
                ),
                policy=policy,
                anchor=dict(
                    identity=public["fingerprint"], ca_digest=public["ca_digest"]
                ),
                generation=1,
                trust=1,
                public_sha256=sha256(
                    wire.canonical({k: v for k, v in material.items() if k != "key"})
                ).hexdigest(),
            )
        ],
    )
    authority = ec.generate_private_key(ec.SECP256R1())
    pub = (
        authority.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    signature = base64.b64encode(
        authority.sign(wire.canonical(plan), ec.ECDSA(hashes.SHA256()))
    ).decode()
    return SimpleNamespace(
        rig=rig,
        store=store,
        db=db,
        engine=engine,
        row=row,
        connection=connection,
        project=project,
        before=before,
        plan=plan,
        signature=signature,
        pub=pub,
        material=material,
    )


def test_signed_migration_preserves_main_history_and_stamp(tmp_path, monkeypatch):
    x = scenario(tmp_path, monkeypatch)
    try:
        old = x.before
        book = Ledger(old)
        book.hold("original unknown outcome; must not be cleared")
        with book.tx(write=True) as db:
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?,?,?,?,?)",
                (old.owner, "original-session", old.stamp, 1, 3600, 9999999999, 1),
            )
            db.execute(
                "INSERT INTO controls VALUES(?,?,?,?,?,?,?)",
                (
                    "original-control",
                    old.owner,
                    old.stamp,
                    "reset",
                    "original-session",
                    1,
                    "open",
                ),
            )
        ledger_bytes = book.path.read_bytes()
        install(x.db, x.store, x.plan, x.signature, x.pub, {"model": x.material})
        assert (
            install(x.db, x.store, x.plan, x.signature, x.pub, {"model": x.material})[
                "installed"
            ]
            == 1
        )
        assert vault.unprotect(x.row.project_id, x.row.encrypted) == {
            "managed_enrollment": "model"
        }
        assert x.row.public["fingerprint"] == old.identity
        assert x.db.get(m.Project, x.project.id).token_hash == "original token hash"
        assert x.db.get(m.Dataset, "original-dataset").name == "historical dataset"
        after = resident.make_binding(x.db, x.connection, allow_unverified=True)
        assert after.stamp == old.stamp and after.revision == old.revision
        assert managed.resolve(x.row, binding=after)["generation"] == 1
        x.rig.store = x.store
        x.rig.policies = {"model": x.rig.policies["model"]}
        x.rig.peer = Peer(x.rig)
        coordinator = Coordinator(x.store, x.rig.peer, x.rig.signer)
        assert coordinator.advance("model") == "done"
        fresh = resident.make_binding(x.db, x.connection, allow_unverified=True)
        assert fresh.stamp == old.stamp and fresh.identity == old.identity
        assert managed.resolve(x.row, binding=fresh)["generation"] == 2
        assert managed.public(x.row)["fingerprint"] != old.identity
        assert connections.credential_context(old)
        assert ledger_bytes == book.path.read_bytes()
        with pytest.raises(BindingError):
            book.available()
        with book.tx() as db:
            assert book.session(db, "original-session")["gen"] == 1
    finally:
        x.db.close()
        x.engine.dispose()


@pytest.mark.parametrize("crash_after", ["store_prepare", "main_commit"])
def test_migration_restart_is_fail_closed(tmp_path, monkeypatch, crash_after):
    x = scenario(tmp_path, monkeypatch)
    original_commit = x.db.commit
    original_activate = x.store.activate_enrollment
    try:
        if crash_after == "store_prepare":
            monkeypatch.setattr(
                x.db,
                "commit",
                lambda: (_ for _ in ()).throw(RuntimeError("synthetic crash")),
            )
        else:
            monkeypatch.setattr(
                x.store,
                "activate_enrollment",
                lambda _: (_ for _ in ()).throw(RuntimeError("synthetic crash")),
            )
        with pytest.raises(RuntimeError):
            install(x.db, x.store, x.plan, x.signature, x.pub, {"model": x.material})
        x.db.rollback()
        x.db.expire_all()
        row = x.db.get(m.ConnectionCredential, x.row.id)
        if crash_after == "main_commit":
            with pytest.raises(pki.CertificateError):
                vault.reveal(row)
        monkeypatch.setattr(x.db, "commit", original_commit)
        monkeypatch.setattr(x.store, "activate_enrollment", original_activate)
        install(x.db, x.store, x.plan, x.signature, x.pub, {"model": x.material})
        assert vault.reveal(row)["cert"] == x.material["cert"]
        x.store.path.rename(tmp_path / "lost-store.sqlite")
        with pytest.raises(pki.CertificateError):
            vault.reveal(row)
        assert managed.public(row)["renewal"]["state"] == "unavailable"
    finally:
        x.db.close()
        x.engine.dispose()


def test_no_cross_scope_or_unsigned_enrollment(tmp_path, monkeypatch):
    x = scenario(tmp_path, monkeypatch)
    try:
        tampered = {**x.plan, "plan_id": "tampered"}
        with pytest.raises(pki.CertificateError):
            install(x.db, x.store, tampered, x.signature, x.pub, {"model": x.material})
        install(x.db, x.store, x.plan, x.signature, x.pub, {"model": x.material})
        from dataclasses import replace

        for b in [
            replace(x.before, environment="other"),
            replace(x.before, adapter="xiyue.business"),
            replace(x.before, target_id="other"),
        ]:
            with pytest.raises(pki.CertificateError):
                managed.resolve(x.row, binding=b)
        x.store.revoke("model")
        with pytest.raises(pki.CertificateError):
            install(x.db, x.store, x.plan, x.signature, x.pub, {"model": x.material})
    finally:
        x.db.close()
        x.engine.dispose()


def test_channel_rechecks_credentials_every_exchange(monkeypatch):
    from app.adapters.xiyue.transport import Channel

    b = SimpleNamespace(credential_id="fixture")
    called = []
    monkeypatch.setattr(
        connections, "credential_context", lambda _: called.append(1) or object()
    )
    channel = Channel(b)
    first = channel.tls_context()
    second = channel.tls_context()
    assert first is not second and len(called) == 2


def test_initial_plan_cannot_recreate_missing_managed_state(tmp_path, monkeypatch):
    x = scenario(tmp_path, monkeypatch)
    try:
        install(x.db, x.store, x.plan, x.signature, x.pub, {"model": x.material})
        replacement = Store(
            tmp_path / "replacement.sqlite", x.rig.protect, x.rig.reveal, create=True
        )
        with pytest.raises(pki.CertificateError):
            install(
                x.db, replacement, x.plan, x.signature, x.pub, {"model": x.material}
            )
        assert replacement.list_enrollments() == []
        assert vault.unprotect(x.row.project_id, x.row.encrypted) == {
            "managed_enrollment": "model"
        }
    finally:
        x.db.close()
        x.engine.dispose()


def test_worker_configuration_failure_does_not_block_history(tmp_path, monkeypatch):
    from app.services.certificates import runtime

    monkeypatch.setenv(
        "AI_EVAL_CERT_RENEWAL_CONFIG", str(tmp_path / "nonexistent.json")
    )
    assert runtime.start() is None
    assert runtime.scheduler_health()["state"] == "failed"
    monkeypatch.delenv("AI_EVAL_CERT_RENEWAL_CONFIG")
    assert runtime.start() is None
    assert runtime.scheduler_health()["state"] == "not_installed"
