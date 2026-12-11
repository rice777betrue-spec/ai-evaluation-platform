"""Product adapter lifecycle, trust, idempotency and mapping. Only local mTLS fixtures."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from time import monotonic
from uuid import uuid4

import pytest
from app.adapters.contract import CapabilityError, EvaluationRequest, Status
from app.adapters.registry import registry
from app.adapters.runner import AdapterRunner
from app.adapters.xiyue import protocol as p
from app.adapters.xiyue.adapter import XiyueAdapter
from app.adapters.xiyue.bindings import BindingError, catalogue, resolve
from app.adapters.xiyue.ops import main as ops
from app.adapters.xiyue.transport import Offline
from app.services.runs import collect_evidence
from xiyue_fixture import MSG
from xiyue_fixture import certs as certs  # noqa: PLC0414 -- re-export the pytest fixture
from xiyue_fixture import wire as wire  # noqa: PLC0414 -- re-export the pytest fixture


def lease(w, mode, **kw):
    b = w.bind(uuid4().hex, mode, **kw)
    a = XiyueAdapter(resolve(b["project_id"], b["target_id"], b["adapter"]))
    a.verify()
    return a


def question(sid, turn=1, **kw):
    return EvaluationRequest(
        uuid4().hex,
        uuid4().hex,
        turn,
        "仅合成合同文本",
        session_id=sid,
        timeout_ms=5000,
        require_isolation=True,
        require_trace=True,
        **kw,
    )


def test_trust_boundary(wire, monkeypatch):
    b = wire.bind(uuid4().hex, "business")
    a = XiyueAdapter(resolve(b["project_id"], b["target_id"], b["adapter"]))
    with pytest.raises(BindingError):
        a.get_capabilities()
    assert a.verify()["manifest"] == wire.manifests["business"]
    assert a.get_capabilities().source == "real"
    before = len(wire.calls)
    for project, target, key in (
        (uuid4().hex, b["target_id"], b["adapter"]),
        (b["project_id"], b["target_id"], "xiyue.model"),
        (b["project_id"], uuid4().hex, b["adapter"]),
    ):
        with pytest.raises(BindingError), registry.lease_target(project, target, key):
            pass
    with pytest.raises(CapabilityError), registry.lease("xiyue.business"):
        pass
    wire.rows = [{**b, "project_id": uuid4().hex, "target_id": uuid4().hex}]
    wire.save()
    row = wire.rows[0]
    with (
        pytest.raises(BindingError),
        registry.lease_target(row["project_id"], row["target_id"], row["adapter"]),
    ):
        pass
    wire.rows = [b, {**row, "target_id": uuid4().hex}]
    wire.save()
    with pytest.raises(BindingError):
        catalogue()
    monkeypatch.delenv("AI_EVAL_XIYUE_BINDINGS")
    assert catalogue() == []
    with pytest.raises(BindingError):
        a.create_session()
    assert len(wire.calls) == before


@pytest.mark.parametrize("side", ["server", "client"])
def test_tls_rejects_wrong_issuer(wire, side):
    row = wire.bind(
        uuid4().hex, "model", cert="foreign-model" if side == "client" else "model"
    )
    if side == "server":
        row["ca_file"] = str(wire.certs / "foreign-ca.pem")
        wire.save()
    a = XiyueAdapter(resolve(row["project_id"], row["target_id"], row["adapter"]))
    assert not a.health_check() and not wire.calls
    with pytest.raises((BindingError, Offline)):
        a.create_session()
    assert wire.calls == [] and not a.book.receipts()["controls"]


def test_controls_recover_without_replay(wire):
    a = lease(wire, "business")
    wire.filter = lambda method, path, v: None if method != "GET" else v
    sid = a.create_session()
    assert len(wire.sessions) == 1
    with pytest.raises(BindingError):
        a.create_session()
    a.reset_session(sid)
    assert wire.sessions["business", sid]["generation"] == 2
    a.close_session(sid)
    a.close_session(sid)
    assert not wire.sessions and not a.book.receipts()["sessions"]
    assert [item[1] for item in wire.calls if item[1] != "GET"] == [
        "POST",
        "POST",
        "DELETE",
    ]
    assert len([item for item in wire.calls if item[2].startswith("/controls/")]) == 3


def test_unconfirmed_control_quarantines_across_restart(wire):
    a = lease(wire, "business")
    wire.filter = lambda method, path, v: (
        None if method == "POST" or "/controls/" in path else v
    )
    with pytest.raises(BindingError):
        a.create_session()
    a = XiyueAdapter(a.b)
    with pytest.raises(BindingError):
        a.create_session()
    (row,) = a.book.receipts()["controls"]
    wire.filter = lambda m, p, v: v
    assert a.read_control(row["id"])["session_id"] == next(iter(wire.sessions))[1]
    assert len([r for r in wire.calls if r[1] == "POST"]) == 1
    sid = a.book.receipts()["sessions"][0]["sid"]
    a.close_session(sid)


@pytest.mark.parametrize("mode", ["business", "model"])
def test_scoped_session_and_trace(wire, mode):
    a = lease(wire, mode)
    other = lease(wire, "business" if mode == "model" else "model")
    sid = a.create_session()
    q = question(sid)
    run = AdapterRunner(a)
    r = run.run(q)
    assert (
        r.status == "succeeded"
        and r.source == "real"
        and r.duration_ms > 0
        and r.extensions["xiyue"]["device_duration_ms"]
        == MSG[("model-only" if mode == "model" else "business-off") + "-result"][
            "device_duration_ms"
        ]
    )
    before = len(wire.calls)
    with pytest.raises(BindingError):
        other.end_if_active(sid)
    with pytest.raises(KeyError):
        other.get_trace(r.trace_id)
    with pytest.raises(KeyError):
        other.read_request(r.extensions["xiyue"]["request_id"])
    assert len(wire.calls) == before
    t = run.trace(r.trace_id, request=q)
    assert t.session_id == sid and isinstance(t.spans, tuple)
    assert run.run(question(sid, 2)).status == Status.OK
    assert len(wire.posted) == 2 and wire.posted[1]["generation"] == 1
    a.reset_session(sid)
    assert (
        run.run(question(sid)).status == Status.OK
        and wire.posted[-1]["generation"] == 2
    )
    a.close_session(sid)
    assert run.trace(r.trace_id, request=q) == t
    assert run.run(question(sid)).status == Status.REJECTED and len(wire.posted) == 3


def test_deadline_and_read_only_reconciliation(wire):
    a = lease(wire, "business")
    sid = a.create_session()
    q = question(sid)

    def pending(method, path, v):
        if path == "/requests" or path.startswith("/requests/"):
            return 202, {
                **MSG["business-off-pending"],
                **{k: v[1][k] for k in p.CORRELATION},
            }
        return v

    wire.filter = pending
    r = a.execute(q, deadline=monotonic() + 0.24)
    assert r.status == "unknown" and not r.output
    ident = wire.posted[0]["request_id"]
    a = XiyueAdapter(a.b)
    with pytest.raises(BindingError):
        a.book.available()
    with pytest.raises(BindingError):
        a.close_session(sid)
    assert a.execute(question(sid, 2), deadline=monotonic() + 2).status == "rejected"
    wire.filter = lambda m, path, v: v
    assert a.read_request(ident).status == "succeeded"
    assert r.status == "unknown"
    assert (
        a.execute(q, deadline=monotonic() + 2).status == "succeeded"
    )  # GET the existing receipt.
    assert (
        a.execute(replace(q, input="不同的合成文本"), deadline=monotonic() + 2).status
        == "rejected"
    )
    assert len(wire.posted) == 1
    a.close_session(sid)


def test_concurrent_duplicate_slot(wire):
    a = lease(wire, "model")
    sid = a.create_session()
    q = question(sid)
    entered = Event()
    release = Event()

    def delay(method, path, v):
        if method == "POST" and path == "/requests":
            entered.set()
            release.wait(4)
        return v

    wire.filter = delay
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(a.execute, q, deadline=monotonic() + 5)
        try:
            assert entered.wait(3)
            assert a.execute(q, deadline=monotonic() + 2).status == "succeeded"
            assert (
                a.execute(
                    replace(q, case_id=uuid4().hex), deadline=monotonic() + 2
                ).status
                == "rejected"
            )
        finally:
            release.set()
        assert first.result().status == "succeeded"
    assert len(wire.posted) == 1


def test_untrusted_receipt_and_trace_not_scored(wire):
    a = lease(wire, "business")
    sid = a.create_session()
    q = question(sid)
    runner = AdapterRunner(a)
    wire.scenario["business"] = "business-partial"
    r = runner.run(q)
    assert r.status == "failed" and r.output == MSG["business-partial-result"]["output"]
    t, quality = collect_evidence(q, r, runner)
    assert quality == "observed" and any(
        s.name == "xy.light.command.off" and s.state == "completed" for s in t.spans
    )
    wire.filter = lambda m, path, v: (
        (200, {**v[1], "turn_id": 99}) if path.startswith("/traces/") else v
    )
    assert collect_evidence(q, r, runner) == (None, "invalid")
    wire.filter = lambda m, path, v: (
        (410, MSG["foreign-id"]) if path.startswith("/traces/") else v
    )
    assert (
        collect_evidence(q, r, runner) == (None, "unavailable") and r.status == "failed"
    )
    wire.filter = lambda m, path, v: (
        (200, {**v[1], "generation": 9}) if path == "/requests" else v
    )
    bad = runner.run(question(sid, 2))
    assert bad.status == "unknown" and bad.output is None and bad.trace_id is None
    assert not a.health_check()


def test_expired_session_and_operational_cleanup(wire, monkeypatch, capsys):
    a = lease(wire, "business")
    sid = a.create_session()
    q = question(sid)
    assert AdapterRunner(a).run(q).status == "succeeded"
    with a.book.tx(write=True) as db:
        db.execute("UPDATE sessions SET expires=0")
    assert a.execute(question(sid, 2), deadline=monotonic() + 2).status == "rejected"
    with pytest.raises(BindingError):
        a.create_session()  # local TTL is not proof of physical cleanup
    dbpath = wire.tmp / "platform-test.sqlite"
    dbpath.touch()
    cli = [
        "--db",
        str(dbpath),
        "--project",
        a.b.project_id,
        "--target",
        a.b.target_id,
        "--mode",
        "business",
    ]
    count = len(wire.calls)
    ops(cli + ["status", "--run", q.run_id])
    (entry,) = json.loads(capsys.readouterr().out)
    assert len(wire.calls) == count
    ops(cli + ["read-request", entry["id"]])
    assert (
        json.loads(capsys.readouterr().out)["state"] == "succeeded"
        and len(wire.posted) == 1
    )
    ops(cli + ["close-session", sid])
    assert not a.book.receipts()["sessions"]


def test_no_delivery_vs_unknown_and_isolation_gate(wire):
    a = lease(wire, "business")
    sid = a.create_session()
    q = question(sid)
    q2 = question(sid, 2)
    assert a.execute(q, deadline=monotonic() - 1).error.phase == "preflight"
    assert not wire.posted
    wire.before = lambda m, r: (
        (
            503,
            {
                **MSG["bad-generation"],
                "code": "resource_busy",
                "message": "synthetic secret (never display)",
            },
        )
        if r == "/requests"
        else None
    )
    r = a.execute(q, deadline=monotonic() + 2)
    assert (r.status, r.error.code) == (
        "failed",
        "not_dispatched",
    ) and "secret" not in r.error.message
    wire.before = lambda m, r: (
        (503, {**MSG["bad-generation"], "code": "isolation_unavailable"})
        if r == "/requests"
        else None
    )
    r = a.execute(q2, deadline=monotonic() + 2)
    assert not wire.posted and r.error.code == "isolation_unavailable"
    with pytest.raises(BindingError):
        a.book.available()


def test_frozen_manifest_id_across_binding_revisions(wire):
    a = lease(wire, "model")
    row = wire.rows[0]
    row["revision"] = "r2"
    wire.manifests["model"] = {**wire.manifests["model"], "weights_sha256": "7" * 64}
    mf = wire.tmp / "r2.json"
    mf.write_text(json.dumps(wire.manifests["model"]), encoding="utf8")
    row["manifest_file"] = str(mf)
    wire.save()
    b = XiyueAdapter(resolve(a.b.project_id, a.b.target_id, a.b.adapter))
    with pytest.raises(BindingError):
        b.verify()
    assert not wire.sessions and not wire.posted


@pytest.mark.parametrize(
    "runtime",
    ["unknown", "sdk-double", "pipe-double", "fixture-runtime", "new-runtime"],
)
def test_runtime_must_be_approved_and_not_a_double(wire, monkeypatch, runtime):
    wire.manifests["model"]["runtime_id"] = runtime
    row = wire.bind(uuid4().hex, "model")
    with pytest.raises(BindingError):
        catalogue()
    monkeypatch.setenv("AI_EVAL_XIYUE_RUNTIME_IDS", runtime)
    if runtime == "new-runtime":
        assert (
            resolve(row["project_id"], row["target_id"], row["adapter"]).manifest[
                "runtime_id"
            ]
            == runtime
        )
    else:
        with pytest.raises(BindingError):
            catalogue()
    assert not wire.calls


def test_invalid_tree_and_changed_frozen_trace(wire):
    a = lease(wire, "model")
    sid = a.create_session()
    q = question(sid)
    r = AdapterRunner(a).run(q)

    def changed(change):
        def reply(m, path, val):
            if path.startswith("/traces/"):
                s = val[1]["spans"]
                change(s)
            return val

        return reply

    wire.filter = changed(lambda s: s[1].update(parent_id=None))
    with pytest.raises(ValueError):
        a.get_trace(r.trace_id)
    wire.filter = lambda m, path, v: v
    assert a.get_trace(r.trace_id).spans
    wire.filter = changed(lambda s: s[-1]["detail"].update(output_bytes=20))
    with pytest.raises(ValueError):
        a.get_trace(r.trace_id)
    with pytest.raises(BindingError):
        a.book.available()
    assert len(wire.posted) == 1


def test_effective_override_is_checked_after_actual_call(wire):
    wire.caps["model"].update(system_prompt=True, inference_parameters=["temperature"])
    a = lease(wire, "model")
    sid = a.create_session()
    cfg = {"system_prompt": "合成测试前缀", "inference": {"temperature": 0.4}}
    expected = p.expected_config(wire.manifests["model"], cfg)

    def confirm(method, path, val):
        if path == "/requests":
            return 200, {
                **val[1],
                "effective_parameters": expected[1],
                "effective_config_sha256": expected[2],
            }
        return val

    wire.filter = confirm
    q = question(sid, config=cfg)
    r = AdapterRunner(a).run(q)
    assert (
        r.status == "succeeded"
        and r.extensions["xiyue"]["effective_config_sha256"] == expected[2]
    )
    assert wire.posted[0]["config"] == cfg
    wire.filter = lambda m, path, v: v
    r = AdapterRunner(a).run(question(sid, 2, config=cfg))
    assert r.status == "unknown" and r.output is None
    with pytest.raises(BindingError):
        a.book.available()


def test_control_read_cannot_switch_session_after_success(wire):
    a = lease(wire, "model")
    sid = a.create_session()
    control_id = next(k for owner, k in wire.controls if owner == "model")
    assert a.read_control(control_id)["session_id"] == sid
    wire.filter = lambda m, r, v: (
        (
            200,
            {**v[1], "session": {**v[1]["session"], "session_id": "different-session"}},
        )
        if r.startswith("/controls/")
        else v
    )
    with pytest.raises(ValueError):
        a.read_control(control_id)
    with pytest.raises(BindingError):
        a.book.available()
    assert not wire.posted and len(wire.sessions) == 1


def test_slow_dns_is_bounded_without_late_network_dispatch(wire, monkeypatch):
    from app.adapters.xiyue import transport
    from app.adapters.xiyue.transport import NotSent

    row = wire.bind(uuid4().hex, "model")
    row["base_url"] = wire.url.replace("127.0.0.1", "contract.invalid")
    wire.save()
    a = XiyueAdapter(resolve(row["project_id"], row["target_id"], row["adapter"]))
    entered, release, done = Event(), Event(), Event()

    def slow(host, port, **unused):
        entered.set()
        release.wait(2)
        done.set()
        return []

    monkeypatch.setattr(transport.socket, "getaddrinfo", slow)
    start = monotonic()
    try:
        with pytest.raises(NotSent):
            a.wire.exchange("GET", "/health", deadline=start + 0.12)
        assert entered.is_set() and monotonic() - start < 1 and not wire.calls
    finally:
        release.set()
    assert done.wait(1) and not wire.calls
