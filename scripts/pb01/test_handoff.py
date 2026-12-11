"""No server launch, OS signal, schema migration, or test database in this suite."""

import asyncio
import json
from datetime import UTC
from unittest.mock import Mock

import pb01_ctl as ctl
import pb01_lab as lab
import pb01_owner as owners
import pytest
from filelock import Timeout
from pb01_host import InspectionOnly, safe_read, should_stop
from pb01_legacy import exclusive_members


@pytest.mark.parametrize(
    "listeners,processes,dbfree,hostfree",
    [
        ([{"pid": 123}], [], True, True),
        ([], [{"pid": 456}], True, True),
        ([], [], False, True),
        ([], [], True, False),
    ],
)
def test_cannot_launch_into_partial_or_occupied_slot(
    listeners, processes, dbfree, hostfree
):
    with pytest.raises(lab.Refuse):
        ctl.require_free(
            {"listeners": listeners, "processes": processes}, dbfree, hostfree
        )


def test_unknown_listener_not_signalled():
    with pytest.raises(lab.Refuse, match="unrecognized listener"):
        owners.identify(
            {"listeners": [{"address": "127.0.0.1", "pid": 88}], "processes": []}
        )


@pytest.mark.parametrize("members", [[1, 2, 3, 4], [1, 3], [2, 3], [1, 2]])
def test_legacy_interrupt_requires_exclusive_console(members):
    with pytest.raises(lab.Refuse):
        exclusive_members(members, {"members": [{"pid": 1}, {"pid": 2}]}, 3)


def test_only_own_console():
    exclusive_members([1, 2, 3], {"members": [{"pid": 1}, {"pid": 2}]}, 3)


def test_fresh_generation_ignores_stale_stop(tmp_path):
    path = tmp_path / "stop.json"
    assert not should_stop(tmp_path, "new")
    lab.publish(path, {"generation": "old", "action": "graceful-stop"})
    assert not should_stop(tmp_path, "new")
    lab.publish(path, {"generation": "new", "action": "graceful-stop"}, replace=True)
    assert should_stop(tmp_path, "new")


def test_transition_lock_is_nonblocking(tmp_path):
    lock = tmp_path / "switch.lock"
    with lab.lock_at(lock), pytest.raises(Timeout), lab.lock_at(lock):
        pytest.fail("second operation acquired the lock")


@pytest.mark.parametrize(
    "kind", ["task", "score", "hold", "session", "control", "request"]
)
def test_unsettled_state_refuses_operation(kind):
    state = {
        "main": {
            "unsettled": int(kind == "task"),
            "pending_scores": int(kind == "score"),
        },
        "ledger": {"outstanding": {kind: int(kind not in ("task", "score"))}},
    }
    with pytest.raises(lab.Refuse):
        lab.quiet(state)


@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", lab.BASE + "/tasks"),
        ("POST", lab.BASE + "/targets"),
        ("DELETE", lab.BASE),
        ("GET", lab.BASE + "/targets/example/health"),
        ("GET", lab.BASE + "/targets/example/capabilities"),
    ],
)
def test_dangerous_route_blocked_before_app(method, path):
    calls = []

    async def app(*args):
        pytest.fail("business handler must not be entered")

    async def send(msg):
        calls.append(msg)

    asyncio.run(
        InspectionOnly(app)(
            {"type": "http", "method": method, "path": path}, None, send
        )
    )
    assert (
        calls[0]["status"] == 423
        and json.loads(calls[-1]["body"])["error"]["code"] == "pb01_read_only"
    )


def test_read_only_preserves_authorization_boundary():
    assert safe_read(lab.BASE + "/xiyue-bindings") and safe_read("/api/v1/health")
    assert not safe_read("/api/v1/projects/other/xiyue-bindings")


def fake_controller(monkeypatch, tmp_path):
    owner = {"mode": "sealed", "generation": "a" * 32}
    state = {"main": {"file_id": ["1", "2"]}, "ledger": {"file_id": ["1", "3"]}}
    monkeypatch.setattr(ctl, "OPS", tmp_path)
    lab.publish(tmp_path / "identity.json", ctl.ids(state))
    monkeypatch.setattr(ctl, "private_setup", lambda: None)
    monkeypatch.setattr(ctl, "database_state", lambda: state)
    monkeypatch.setattr(ctl, "quiet", lambda s: None)
    monkeypatch.setattr(ctl, "check_alive", lambda o: {"owner": o})
    monkeypatch.setattr(ctl, "slot", lambda: owner)
    return owner, state


def test_noop_keeps_same_generation(monkeypatch, tmp_path):
    fake_controller(monkeypatch, tmp_path)
    monkeypatch.setattr(ctl, "release", Mock(side_effect=AssertionError))
    monkeypatch.setattr(ctl, "launch", Mock(side_effect=AssertionError))
    assert ctl.operate("sealed")["event"] == "unchanged"


def test_no_launch_if_stop_not_confirmed(monkeypatch, tmp_path):
    fake_controller(monkeypatch, tmp_path)
    monkeypatch.setattr(ctl, "release", Mock(side_effect=lab.Refuse("unconfirmed")))
    launch = Mock()
    monkeypatch.setattr(ctl, "launch", launch)
    with pytest.raises(lab.Refuse):
        ctl.operate("field-offline")
    launch.assert_not_called()


def test_db_replacement_veto(monkeypatch, tmp_path):
    _, state = fake_controller(monkeypatch, tmp_path)
    state["ledger"]["file_id"] = ["1", "9"]
    with pytest.raises(lab.Refuse, match="identity changed"):
        ctl.operate("field-offline")


def test_ready_timeout_does_not_trigger_relaunch():
    with pytest.raises(lab.Refuse):
        ctl.until(lambda: False, "missing readiness", 0)


def test_no_wildcard_live_mode():
    with pytest.raises(lab.Refuse):
        ctl.launch("live")


def test_unconfirmed_start_cannot_restore(monkeypatch, tmp_path):
    fake_controller(monkeypatch, tmp_path)
    monkeypatch.setattr(ctl, "slot", lambda: None)
    lab.publish(tmp_path / "position.json", {"state": "starting"})
    with pytest.raises(lab.Refuse, match="release ticket"):
        ctl.operate("restore")


def test_running_owner_not_recovered_as_parked(monkeypatch, tmp_path):
    owner, _ = fake_controller(monkeypatch, tmp_path)
    lab.publish(tmp_path / "intent.json", owner)
    lab.publish(tmp_path / "position.json", dict(state="starting", **owner))
    with pytest.raises(lab.Refuse, match="still exists"):
        ctl.operate("recover-parked")


def test_status_gets_only(monkeypatch):
    seen = []
    metric = "a" * 32

    def fake(path, *, auth=False, denied_post=False):
        assert not denied_post
        seen.append(path)
        if path == "/":
            return (200, (lab.LAB / "dist/index.html").read_bytes())
        if path == lab.BASE and not auth:
            return 401, b"{}"
        data = {
            lab.BASE: {"id": lab.PROJECT},
            lab.BASE + "/metrics": [{"id": metric}],
            lab.BASE + "/metrics/" + metric + "/versions": [
                {"id": i} for i in lab.RULES
            ],
        }.get(path, [])
        return 200, json.dumps({"data": data}).encode()

    monkeypatch.setattr(lab, "local_http", fake)
    assert lab.local_checks("sealed")["negative_write_probes"] == {}


def test_missing_positive_exit_never_grants_release(monkeypatch, tmp_path):
    fake_controller(monkeypatch, tmp_path)
    g = "c" * 32
    (tmp_path / g).mkdir()
    lab.publish(
        tmp_path / g / "exit.json",
        {"pid": 7, "generation": g, "normal_lifespan_exit": False},
    )
    monkeypatch.setattr(ctl, "inventory", lambda: {"listeners": [], "processes": []})
    monkeypatch.setattr(ctl, "free_slot", dict)
    with pytest.raises(lab.Refuse, match="not proven"):
        ctl.confirm_stopped({"mode": "sealed", "generation": g, "listener_pid": 7})
    assert not (tmp_path / "position.json").exists()


def test_new_window_rejects_real_closed_lease():
    from datetime import datetime

    import pb01_window as window

    with pytest.raises(lab.Refuse, match="Closed or invalid"):
        window.bind_approval(window.SRC.parent / "交接", datetime.now(UTC))


@pytest.mark.parametrize(
    "name", ["../other", "fresh", "PRE002B-20261209-173250-business-01"]
)
def test_unsafe_window_folder(name):
    import pb01_window as window

    with pytest.raises(lab.Refuse):
        window.new_id(name)


def test_checked_templates_only_compile():
    import pb01_window as w

    code, client = w.rendered()
    assert b"from field_runtime import" in client
    assert b"STATE=LAB/'field-window-01'" not in code
    assert (
        b"check_permit(STATE,permit)" in code and b"with field_socket(s,STATE)" in code
    )
    assert (
        b"NEW_APPROVAL['human_approval_reference']" in code
        and b"guarded_exchange(observe,STATE" in code
    )


@pytest.mark.parametrize(
    "condition",
    [
        "expired",
        "business",
        "wrong_owner",
        "changed_lease",
        "missing_approval",
        "stale_ready",
        "not_pristine",
        "valid",
    ],
)
def test_fresh_grant_validation_only(tmp_path, condition):
    from datetime import datetime, timedelta

    import pb01_window as w

    # Local synthetic dictionaries for the permission gate, not permits or device results.
    at = datetime.now(UTC).replace(microsecond=0)
    start = at - timedelta(seconds=10)
    end = start + timedelta(minutes=30)
    old = lab.read(w.SRC.parent / "交接/lease-approved.json")
    lease = dict(
        old,
        window_id="PRE002B-20991231-000001-model-01",
        not_before=start.isoformat(),
        not_after=end.isoformat(),
        approval_reference="fixture only",
    )
    if condition == "business":
        lease["business_allowed"] = True
    if condition == "expired":
        lease["not_after"] = (at - timedelta(seconds=2)).isoformat()
    profile = tmp_path / "profile.json"
    lab.publish(profile, {})
    lab.publish(
        tmp_path / "manifest.raw.json",
        {
            "load_verified": True,
            "mode": "model",
            "profile_sha256": lab.sha(profile),
            "business_commit": lease["deployment_commit"],
        },
    )
    ready = {
        "at": (
            start - timedelta(seconds=1) if condition == "stale_ready" else at
        ).isoformat(),
        "counts": {
            "sessions": 0,
            "controls": int(condition == "not_pristine"),
            "requests": 0,
        },
    }
    lab.publish(tmp_path / "device-ready-original.json", ready)
    lab.publish(tmp_path / "lease-approved.json", lease)
    a = {
        "window_id": lease["window_id"],
        "project_id": ("wrong" if condition == "wrong_owner" else lab.PROJECT),
        "target_id": lab.TARGET,
        "human_approval_reference": "local isolated test only",
        "external_judge": False,
        "batch": False,
    }
    for key, n in [
        ("lease", "lease-approved.json"),
        ("ready", "device-ready-original.json"),
        ("manifest", "manifest.raw.json"),
        ("profile", "profile.json"),
    ]:
        a[key + "_sha256"] = lab.sha(tmp_path / n)
    if condition == "changed_lease":
        a["lease_sha256"] = "0" * 64
    if condition != "missing_approval":
        lab.publish(tmp_path / "operator-approval.json", a)
    if condition == "valid":
        assert w.bind_approval(tmp_path, at)[0] == lease["window_id"]
    else:
        with pytest.raises((lab.Refuse, FileNotFoundError)):
            w.bind_approval(tmp_path, at)
    assert not (tmp_path / "permit.json").exists()
