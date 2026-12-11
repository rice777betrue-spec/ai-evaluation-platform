"""Temporary PKI and synthetic identities ONLY. No device/service/user data."""

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.services.certificates import pki
from app.services.certificates import protocol as wire
from app.services.certificates.coordinator import Coordinator
from app.services.certificates.signer import Signer
from app.services.certificates.store import Store
from app.services.certificates.transport import Uncertain
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def pem(value):
    return value.public_bytes(serialization.Encoding.PEM).decode()


def private(value):
    return value.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


class Clock:
    def __init__(self):
        self.now = datetime.now(timezone.utc).replace(microsecond=0)

    def __call__(self):
        return self.now


class Rig:
    def __init__(self, path):
        self.path = path
        self.clock = Clock()
        now = self.clock()
        root_key = ec.generate_private_key(ec.SECP256R1())
        issuer_key = ec.generate_private_key(ec.SECP256R1())

        def ca(name, key, parent=None, parent_key=None, depth=0):
            subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
            return (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(parent.subject if parent else subject)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=400))
                .not_valid_after(now + timedelta(days=1000))
                .add_extension(x509.BasicConstraints(ca=True, path_length=depth), True)
                .add_extension(
                    x509.KeyUsage(
                        False, False, False, False, False, True, True, False, False
                    ),
                    True,
                )
                .sign(parent_key or key, hashes.SHA256())
            )

        self.root = pem(ca("TEMP TEST ROOT", root_key, depth=1))
        self.issuer = pem(
            ca(
                "TEMP TEST ISSUER",
                issuer_key,
                x509.load_pem_x509_certificate(self.root.encode()),
                root_key,
            )
        )
        self.issuer_key = private(issuer_key)
        for filename, value in [
            ("issuer.pem", self.issuer),
            ("issuer.key", self.issuer_key),
            ("root.pem", self.root),
        ]:
            (path / filename).write_text(value, "ascii")
        cipher = Fernet(Fernet.generate_key())
        self.protect = lambda project, v: cipher.encrypt(
            wire.canonical({"project": project, "material": v})
        ).decode()

        def reveal(project, value):
            result = json.loads(cipher.decrypt(value.encode()))
            assert result["project"] == project
            return result["material"]

        self.reveal = reveal
        self.store = Store(
            path / "temporary.sqlite",
            self.protect,
            reveal,
            clock=self.clock,
            create=True,
        )
        self.policies = {}
        self.materials = {}
        slots = {}
        for role in ("maintenance", "server", "model", "business"):
            policy = dict(
                role=role,
                subject_cn="fixture-" + role,
                deployment_id="fixture",
                slot_id=role,
                san_ips=["127.0.0.1"] if role == "server" else [],
                san_dns=[],
            )
            self.policies[role] = policy
            key, csr = pki.new_key_and_csr(policy)
            cert = pki.issue(
                csr, policy, self.issuer, self.issuer_key, now=now - timedelta(days=70)
            )
            material = dict(
                cert=cert,
                key=key if role != "server" else None,
                ca=self.root,
                issuer_chain=self.issuer,
                issuer_trust=self.root,
            )
            self.materials[role] = material
            scope = (
                dict(
                    project_id="fixture-project",
                    target_id=role,
                    binding_id=role,
                    mode=role,
                    environment="offline",
                )
                if role in ("model", "business")
                else None
            )
            self.store.enroll(role, "fixture-project", scope, policy, material, None)
            self.store.activate_enrollment(role)
            slots[role] = dict(
                policy=policy,
                trust_generation=1,
                initial_generation=1,
                issuer="fixture-issuer",
            )
        self.signer = Signer(
            dict(
                deployment_id="fixture",
                slots=slots,
                issuers={
                    "fixture-issuer": dict(
                        certificate_file=str(path / "issuer.pem"),
                        key_file=str(path / "issuer.key"),
                        chain_file=str(path / "issuer.pem"),
                        root_file=str(path / "root.pem"),
                    )
                },
            ),
            path / "signer.sqlite",
            clock=self.clock,
        )
        self.peer = Peer(self)
        self.coordinator = Coordinator(self.store, self.peer, self.signer)


class Peer:
    """Explicit control-plane double for crash injection; not a device result."""

    def __init__(self, rig):
        self.rig = rig
        self.jobs = {}
        self.active = {x: 1 for x in rig.policies}
        self.certs = {x: v["cert"] for x, v in rig.materials.items()}
        self.next = {x: 2 for x in self.active}
        self.drop = None
        self.pending = False
        self.calls = []
        self.commits = 0

    def request(self, method, path, body=None, **kwargs):
        wire.route(method, path)
        self.calls.append((method, path))
        r = self.rig
        if path == "/status":
            return 200, wire.message(
                "status",
                "fixture",
                slots=[
                    dict(
                        slot_id=role,
                        role=role,
                        scope=r.store.enrollment(role)["scope"],
                        generation=g,
                        trust_generation=1,
                        fingerprint=pki.fingerprint(pki.certs(self.certs[role])[0]),
                        expires_at=pki.certs(self.certs[role])[
                            0
                        ].not_valid_after_utc.isoformat(),
                        authorization_revoked=False,
                    )
                    for role, g in self.active.items()
                ],
            )
        if path == "/rotations":
            wire.checked(body, "prepare")
            ident = body["rotation_id"]
            role = body["slot_id"]
            assert body["expected_generation"] == self.active[role]
            key, csr = (
                (None, body["csr_pem"])
                if body["csr_pem"]
                else pki.new_key_and_csr(r.policies[role])
            )
            generation = self.next[role]
            self.next[role] += 1
            job = wire.message(
                "rotation",
                "fixture",
                rotation_id=ident,
                slot_id=role,
                state="prepared",
                expected_generation=self.active[role],
                candidate_generation=generation,
                trust_generation=1,
                csr_pem=csr,
                candidate_fingerprint=None,
                overlap_until=None,
            )
            self.jobs[ident] = job
            result = (201, copy.deepcopy(job))
        else:
            parts = path.strip("/").split("/")
            ident = parts[1]
            if ident not in self.jobs:
                return 404, dict(
                    wire_version="xy-cert/1",
                    kind="problem",
                    code="not_found",
                    retryable=False,
                )
            job = self.jobs[ident]
            role = job["slot_id"]
            op = parts[2] if len(parts) > 2 else None
            if op == "commit":
                pki.validate(
                    body["certificate_pem"],
                    body["issuer_chain_pem"],
                    r.root,
                    r.policies[role],
                    csr_pem=job["csr_pem"],
                    now=r.clock(),
                    renewal=True,
                )
                self.commits += 1
                old = pki.certs(self.certs[role])[0]
                job.update(
                    state="committing" if self.pending else "committed",
                    candidate_fingerprint=pki.fingerprint(
                        pki.certs(body["certificate_pem"])[0]
                    ),
                    overlap_until=min(
                        old.not_valid_after_utc, r.clock() + timedelta(days=7)
                    ).isoformat(),
                )
                self.certs[role] = body["certificate_pem"]
                self.active[role] = job["candidate_generation"]
            elif op == "proof":
                if role == "server":
                    assert kwargs["expected_server"] == job["candidate_fingerprint"]
                else:
                    assert (
                        pki.fingerprint(pki.certs(kwargs["material"]["cert"])[0])
                        == job["candidate_fingerprint"]
                    )
                return 200, wire.message(
                    "proof",
                    "fixture",
                    rotation_id=ident,
                    slot_id=role,
                    candidate_generation=job["candidate_generation"],
                    candidate_fingerprint=job["candidate_fingerprint"],
                    proof_token="b" * 64,
                )
            elif op == "confirm":
                assert body["proof_token"] == "b" * 64
                job["state"] = "confirmed"
            elif op == "retire":
                job["state"] = "retired"
            result = (
                202 if job["state"] in ("committing", "recovering") else 200,
                copy.deepcopy(job),
            )
        if self.drop == path:
            self.drop = None
            raise Uncertain("synthetic lost receipt after effect")
        return result


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_contract_examples():
    examples = json.loads(
        (Path(wire.__file__).parent / "contract/examples.json").read_text("utf-8")
    )
    for message in examples["messages"]:
        wire.checked(message)


@pytest.mark.parametrize("role", ["server", "maintenance", "model", "business"])
def test_two_rounds_preserve_identity(rig, role):
    before = rig.store.enrollment(role)
    assert rig.coordinator.advance(role) == "done"
    rig.clock.now += timedelta(days=70)
    assert rig.coordinator.advance(role) == "done"
    after = rig.store.enrollment(role)
    assert (
        after["active"] == 3
        and before["scope"] == after["scope"]
        and before["anchor"] == after["anchor"]
    )
    assert after["last_success"]
    assert rig.store.current(role)["public"]["fingerprint"] != pki.fingerprint(
        pki.certs(rig.materials[role]["cert"])[0]
    )
    assert not any("/eval/" in path for _, path in rig.peer.calls)


@pytest.mark.parametrize("op", ["prepare", "commit", "confirm", "retire"])
def test_lost_receipt_uses_original_rotation(rig, op):
    original = rig.peer.request
    once = [True]

    def drop(method, path, *a, **kw):
        if (
            method == "POST"
            and once[0]
            and ((op == "prepare" and path == "/rotations") or path.endswith("/" + op))
        ):
            rig.peer.drop = path
            once[0] = False
        return original(method, path, *a, **kw)

    rig.peer.request = drop
    with pytest.raises(Uncertain):
        rig.coordinator.advance("model")
    assert rig.coordinator.advance("model") == "done"
    assert len(rig.peer.jobs) == 1 and rig.peer.commits == 1


def test_pending_recovery_never_recommits(rig):
    rig.peer.pending = True
    assert rig.coordinator.advance("model") == "pending"
    assert rig.coordinator.advance("model") == "pending"
    assert rig.peer.commits == 1
    next(iter(rig.peer.jobs.values()))["state"] = "committed"
    assert rig.coordinator.advance("model") == "done"


def test_abort_burned_generation(rig):
    rig.peer.next["model"] = 5
    assert rig.coordinator.advance("model") == "done"
    assert rig.store.enrollment("model")["active"] == 5


@pytest.mark.parametrize(
    "change", ["scope", "san", "purpose", "key", "trust", "expired", "too_long"]
)
def test_certificate_policy_rejects(rig, change):
    policy = dict(rig.policies["model"])
    material = dict(rig.materials["model"])
    if change == "scope":
        policy["subject_cn"] = "other-project"
    if change == "san":
        policy["san_ips"] = ["127.0.0.2"]
    if change == "purpose":
        policy["role"] = "server"
    if change == "key":
        material["key"] = pki.new_key_and_csr(policy)[0]
    if change == "trust":
        material["issuer_trust"] = rig.issuer
    if change == "expired":
        rig.clock.now += timedelta(days=30)
    if change == "too_long":
        # A 90-day leaf shifted to appear issued in the future is invalid too.
        rig.clock.now -= timedelta(days=100)
    with pytest.raises(pki.CertificateError):
        rig.store.material_public(material, policy, renewal=True)


def test_lost_store_fail_closed(rig):
    rig.store.path.rename(rig.path / "saved.sqlite")
    with pytest.raises(pki.CertificateError):
        rig.store.current("model")
    assert not rig.store.path.exists()


@pytest.mark.parametrize("extra", ["duplicate", "unrelated", "leaf"])
def test_supplied_chain_rejects_extra_objects(rig, tmp_path, extra):
    material = rig.materials["model"]
    if extra == "duplicate":
        added = rig.issuer
    elif extra == "leaf":
        added = material["cert"]
    else:
        other_path = tmp_path / "unrelated-test-identity"
        other_path.mkdir()
        added = Rig(other_path).issuer
    with pytest.raises(pki.CertificateError):
        pki.validate(
            material["cert"],
            rig.issuer + added,
            rig.root,
            rig.policies["model"],
            now=rig.clock(),
        )


def test_supplied_chain_may_include_installed_root_once(rig):
    material = rig.materials["model"]
    result = pki.validate(
        material["cert"],
        rig.issuer + rig.root,
        rig.root,
        rig.policies["model"],
        now=rig.clock(),
    )
    assert result["fingerprint"] == pki.fingerprint(pki.certs(material["cert"])[0])


def test_no_plaintext_journal_or_audit(rig):
    rig.coordinator.advance("model")
    raw = rig.store.path.read_bytes()
    assert b"PRIVATE KEY" not in raw and b"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb" not in raw
    with rig.store.tx() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM generations WHERE state='retired' AND encrypted IS NOT NULL"
            ).fetchone()[0]
            == 0
        )


def test_revoke_never_resurrects(rig):
    rig.store.revoke("model")
    with pytest.raises(pki.CertificateError):
        rig.coordinator.advance("model")
    with pytest.raises(pki.CertificateError):
        rig.store.current("model")
    assert rig.store.public("model")["renewal"]["state"] == "revoked"


def test_generation_revoke_fail_closed(rig):
    rig.store.revoke("model", 1)
    with pytest.raises(pki.CertificateError):
        rig.store.current("model")


def test_phase_regression_and_key_replacement_rejected(rig):
    job = rig.store.begin("model", "test-id")
    with pytest.raises(pki.CertificateError):
        rig.store.save_job(job["id"], "confirmed", job["material"])
    data = {**job["material"], "key": "WRONG"}
    with pytest.raises(pki.CertificateError):
        rig.store.save_job(job["id"], "peer_prepared", data)


def test_signer_idempotence_and_scope(rig):
    key, csr = pki.new_key_and_csr(rig.policies["model"])
    request = dict(
        deployment_id="fixture",
        slot_id="model",
        rotation_id="r1",
        candidate_generation=2,
        trust_generation=1,
        csr_pem=csr,
    )
    first = rig.signer.sign(request)
    assert rig.signer.sign(request) == first
    for field, value in [
        ("slot_id", "unregistered"),
        ("deployment_id", "other"),
        ("csr_pem", pki.new_key_and_csr(rig.policies["business"])[1]),
    ]:
        with pytest.raises(pki.CertificateError):
            rig.signer.sign({**request, field: value})
    leaf = pki.certs(first["certificate_pem"])[0]
    assert leaf.not_valid_after_utc - leaf.not_valid_before_utc <= timedelta(days=90)


def test_duplicate_json_and_route_denied():
    for raw in [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":1.0}']:
        with pytest.raises(pki.CertificateError):
            wire.loads(raw)
    for method, path in [
        ("POST", "/eval/v2/requests"),
        ("GET", "/../eval/v2/health"),
        ("POST", "/rotations/r1/../commit"),
    ]:
        with pytest.raises(pki.CertificateError):
            wire.route(method, path)


def test_due_and_priority_no_business_probe(rig):
    result = rig.coordinator.tick()
    assert set(result.values()) == {"done"}
    order = [value["slot_id"] for value in rig.peer.jobs.values()]
    assert order == ["maintenance", "server", "model", "business"]
    assert rig.store.due() == []
    rig.clock.now += timedelta(days=61)
    assert set(rig.store.due()) == set(rig.policies)


@pytest.mark.parametrize(
    "phase",
    [
        "peer_prepared",
        "signed",
        "commit_sent",
        "peer_active",
        "proven",
        "confirmed",
        "local_active",
        "retired",
    ],
)
def test_local_crash_each_stage_resumes_original(rig, monkeypatch, phase):
    original = rig.store.save_job
    activate = rig.store.activate
    crashed = [False]

    def save(ident, stage, material):
        original(ident, stage, material)
        if stage == phase and not crashed[0]:
            crashed[0] = True
            raise RuntimeError("synthetic crash after durable stage")

    def activating(*args, **kw):
        activate(*args, **kw)
        if phase == "local_active" and not crashed[0]:
            crashed[0] = True
            raise RuntimeError("synthetic crash after local activation")

    monkeypatch.setattr(rig.store, "save_job", save)
    monkeypatch.setattr(rig.store, "activate", activating)
    with pytest.raises(RuntimeError):
        rig.coordinator.advance("model")
    assert rig.coordinator.advance("model") == "done"
    assert len(rig.peer.jobs) == 1 and rig.peer.commits == 1


def test_wrong_database_refused_without_modification(tmp_path):
    import sqlite3

    path = tmp_path / "business.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE original(data)")
        db.execute("INSERT INTO original VALUES('keep')")
    before = path.read_bytes()
    with pytest.raises(pki.CertificateError):
        Store(path, lambda *_: None, lambda *_: None, create=True)
    assert path.read_bytes() == before


def test_expired_credential_history_status_available(rig):
    rig.clock.now += timedelta(days=30)
    with pytest.raises(pki.CertificateError):
        rig.store.current("model")
    assert rig.store.public("model")["renewal"]["state"] == "expired"
    result = rig.coordinator.tick()
    assert result["maintenance"] == "needs_attention"
    assert rig.peer.commits == 0


def test_scheduler_lock_and_backoff(rig):
    from filelock import FileLock, Timeout

    with FileLock(str(rig.store.path) + ".renew.lock", timeout=0):
        with pytest.raises(Timeout):
            rig.coordinator.tick()
    rig.peer.pending = True
    assert rig.coordinator.tick() == {"maintenance": "pending"}
    calls = len(rig.peer.calls)
    assert rig.coordinator.tick() == {} and len(rig.peer.calls) == calls
    # The failed dependency must also suppress later roles across new tick passes.
    assert (
        rig.store.enrollment("maintenance")["next_check"]
        == (rig.clock() + timedelta(minutes=1)).isoformat()
    )


def test_candidate_revocation_does_not_fallback(rig):
    from app.services.certificates.runtime import DeploymentTransport

    original = rig.peer.request

    def drop(method, path, *a, **kw):
        if method == "POST" and path.endswith("/retire"):
            raise Uncertain("synthetic prior to retire")
        return original(method, path, *a, **kw)

    rig.peer.request = drop
    with pytest.raises(Uncertain):
        rig.coordinator.advance("maintenance")
    rig.store.revoke("maintenance", 2)
    transport = DeploymentTransport(rig.store, {}, rig.path)
    with pytest.raises(pki.CertificateError):
        transport.credential("maintenance")
    with pytest.raises(pki.CertificateError):
        rig.coordinator.advance("maintenance")
