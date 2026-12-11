"""Real local HTTP/mTLS with synthetic fixture data; no lamp or external judge."""

from uuid import uuid4
import sqlite3
import time

from test_http import API, server, migrated as migrated
from resident_fixture import resident_wire as resident_wire, certs as certs


def connect(api, rig, certs, mode="model"):
    cred = api.post(
        "/connection-credentials",
        dict(
            name="synthetic " + mode,
            ca=(certs / "ca.pem").read_text(),
            cert=(certs / (mode + ".pem")).read_text(),
            key=(certs / (mode + ".key")).read_text(),
        ),
    )
    row = api.post(
        "/connections",
        dict(
            name="synthetic resident " + mode,
            adapter="xiyue." + mode,
            base_url=rig.url,
            environment="offline-fixture",
            credential_id=cred["id"],
            suggested_timeout_ms=12000,
        ),
    )
    return row


def complete(api, rid):
    end = time.monotonic() + 20
    while time.monotonic() < end:
        run = api.do("GET", "/runs/" + rid)
        if run["lifecycle"] in ("completed", "failed", "interrupted", "stopped"):
            return api.do("GET", "/reports/tasks/" + rid)
        time.sleep(0.05)
    raise AssertionError("fixture task did not complete")


def test_no_window_free_input_and_history(migrated, resident_wire, certs):
    env, path = migrated
    rig = resident_wire
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs)
        assert row["state"] == "ready_to_check" and rig.calls == []
        api.do("POST", f"/connections/{row['id']}/verify", {})
        assert rig.calls and all(method == "GET" for _, method, _ in rig.calls)
        first = api.do(
            "POST",
            "/tasks",
            dict(
                client_key=uuid4().hex,
                target_id=row["target_id"],
                input="自由输入，不在任何白名单中",
            ),
            202,
        )
        a = complete(api, first["id"])
        assert a["run"]["execution"] == "succeeded", a
        second = api.do(
            "POST",
            "/tasks",
            dict(
                client_key=uuid4().hex,
                target_id=row["target_id"],
                input="上一轮为什么？请继续。",
                previous_run_id=first["id"],
            ),
            202,
        )
        b = complete(api, second["id"])
        assert b["run"]["execution"] == "succeeded", b
        assert [q["input"] for q in rig.posted] == [
            "自由输入，不在任何白名单中",
            "上一轮为什么？请继续。",
        ]
        api.do("POST", f"/tasks/{second['id']}/end-conversation", {})
        assert not rig.sessions
        before = len(rig.calls)
        assert api.do("GET", "/reports/tasks/" + first["id"])["cases"][0]["turns"][0][
            "output"
        ]
        assert len(rig.calls) == before
        with sqlite3.connect(path) as db:
            assert (
                db.execute("SELECT count(*) FROM connection_windows").fetchone()[0] == 0
            )


def test_business_audio_rule_batch_regression(migrated, resident_wire, certs):
    env, path = migrated
    rig = resident_wire
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs, "business")
        # Starting a task discovers actual versions automatically, without a prior manual verify.
        metric = api.post(
            "/metrics",
            dict(
                name="软件播放完成",
                rule=dict(
                    kind="behavior", value="xy.audio.playback", state="completed"
                ),
            ),
        )
        dataset = api.post("/datasets", {"name": "合成合同数据集"})
        version = api.post(
            f"/datasets/{dataset['id']}/versions",
            {
                "cases": [
                    {"name": "a", "turns": ["任意问题A"]},
                    {"name": "b", "turns": ["任意问题B", "自由追问B"]},
                ]
            },
        )
        task = api.do(
            "POST",
            "/tasks",
            dict(
                client_key=uuid4().hex,
                target_id=row["target_id"],
                dataset_version_id=version["id"],
                metric_version_ids=[metric["id"]],
            ),
            202,
        )
        r = complete(api, task["id"])
        assert r["run"]["execution"] == "succeeded", r
        assert r["run"]["assessment"] == "passed" and len(rig.posted) == 3
        turn = r["cases"][0]["turns"][0]
        assert turn["extensions"]["xiyue"]["speech"]["status"] == "completed"
        assert turn["extensions"]["xiyue"]["speech"]["audibility"] == "not_verified"
        rerun = api.do(
            "POST",
            f"/tasks/{task['id']}/repeat",
            dict(client_key=uuid4().hex, selection="regression"),
            202,
        )
        assert complete(api, rerun["id"])["run"]["execution"] == "succeeded"
        assert len(rig.posted) == 6 and not rig.sessions


def test_busy_is_not_second_instance(migrated, resident_wire, certs):
    env, path = migrated
    rig = resident_wire
    rig.busy = True
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs)
        checked = api.do("POST", f"/connections/{row['id']}/verify", {})
        assert checked["state"] == "verified" and "其他请求" in checked["message"]
        run = api.do(
            "POST",
            "/tasks",
            dict(
                client_key=uuid4().hex,
                target_id=row["target_id"],
                input="只在空闲时执行",
            ),
            202,
        )
        report = complete(api, run["id"])
        assert report["run"]["execution"] == "failed" and not rig.posted
        assert all(
            not any(k in route for k in ("start", "shutdown", "certify", "window"))
            for _, _, route in rig.calls
        )


def test_single_closes_and_new_version_is_automatic(migrated, resident_wire, certs):
    env, path = migrated
    rig = resident_wire
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs)
        key = uuid4().hex
        request = dict(
            client_key=key,
            target_id=row["target_id"],
            input="任意单轮问题",
            session_mode="single",
        )
        first = api.do("POST", "/tasks", request, 202)
        report = complete(api, first["id"])
        assert report["run"]["execution"] == "succeeded" and not rig.sessions
        old = report["snapshot"]["target"]["xiyue"]["manifest"]["manifest_id"]
        before = len(rig.calls)
        assert api.do("POST", "/tasks", request, 202)["id"] == first["id"]
        assert len(rig.calls) == before
        rig.manifests["model"]["manifest_id"] = "synthetic-new-model-revision"
        rig.manifests["model"]["weights_sha256"] = "d" * 64
        second = api.do("POST", "/tasks", {**request, "client_key": uuid4().hex}, 202)
        new = complete(api, second["id"])
        assert new["run"]["execution"] == "succeeded"
        assert new["snapshot"]["target"]["xiyue"]["manifest"]["manifest_id"] != old
        assert (
            api.do("GET", "/reports/tasks/" + first["id"])["snapshot"]["target"][
                "xiyue"
            ]["manifest"]["manifest_id"]
            == old
        )


def test_user_cancel_original_key_and_no_replay(migrated, resident_wire, certs):
    env, path = migrated
    rig = resident_wire
    rig.pending = True
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs)
        run = api.do(
            "POST",
            "/tasks",
            dict(
                client_key=uuid4().hex,
                target_id=row["target_id"],
                input="合成取消场景",
                session_mode="single",
            ),
            202,
        )
        end = time.monotonic() + 10
        while not rig.posted and time.monotonic() < end:
            time.sleep(0.02)
        assert len(rig.posted) == 1
        api.do("POST", f"/tasks/{run['id']}/control/stop", {})
        report = complete(api, run["id"])
        assert report["run"]["lifecycle"] == "stopped"
        assert len(rig.posted) == 1 and not rig.sessions
        assert (
            len(
                [
                    1
                    for _, method, route in rig.calls
                    if method == "POST" and route.endswith("/cancel")
                ]
            )
            == 1
        )


def test_verify_is_read_only_when_idle_session_version_changes(
    migrated, resident_wire, certs
):
    env, path = migrated
    rig = resident_wire
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs)
        request = dict(
            target_id=row["target_id"], input="old idle context", session_mode="multi"
        )
        old = api.do("POST", "/tasks", {**request, "client_key": uuid4().hex}, 202)
        assert complete(api, old["id"])["run"]["execution"] == "succeeded"
        assert len(rig.sessions) == 1
        rig.manifests["model"]["manifest_id"] = "synthetic-new-runtime"
        before = len(rig.calls)
        api.do("POST", "/connections/" + row["id"] + "/verify", {}, 409)
        assert all(method == "GET" for _, method, _ in rig.calls[before:])
        assert len(rig.sessions) == 1
        new = api.do(
            "POST",
            "/tasks",
            {**request, "session_mode": "single", "client_key": uuid4().hex},
            202,
        )
        assert complete(api, new["id"])["run"]["execution"] == "succeeded"
        assert not rig.sessions and len(rig.posted) == 2


def test_tampered_profile_never_dispatches(migrated, resident_wire, certs):
    env, path = migrated
    rig = resident_wire
    rig.profiles["business"]["voice"]["private_voice"] = True
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs, "business")
        api.do("POST", f"/connections/{row['id']}/verify", {}, 409)
        assert (
            all(method == "GET" for _, method, _ in rig.calls)
            and not rig.sessions
            and not rig.posted
        )


def test_lost_execution_receipt_reclaims_without_replay(migrated, resident_wire, certs):
    env, path = migrated
    rig = resident_wire
    rig.filter = lambda method, route, value: (
        None if method == "POST" and route == "/requests" else value
    )
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs)
        run = api.do(
            "POST",
            "/tasks",
            dict(
                client_key=uuid4().hex,
                target_id=row["target_id"],
                input="lost receipt fixture",
                session_mode="single",
            ),
            202,
        )
        report = complete(api, run["id"])
        assert report["run"]["execution"] == "unknown"
        end = time.monotonic() + 12
        while rig.sessions and time.monotonic() < end:
            time.sleep(0.1)
        assert not rig.sessions and len(rig.posted) == 1
        assert (
            len(
                [
                    1
                    for _, method, route in rig.calls
                    if method == "POST" and route == "/requests"
                ]
            )
            == 1
        )
        assert (
            api.do("GET", "/reports/tasks/" + run["id"])["run"]["execution"]
            == "unknown"
        )


def test_lost_close_receipt_original_control_recovery(migrated, resident_wire, certs):
    env, path = migrated
    rig = resident_wire
    blocked = [True]
    rig.filter = lambda method, route, value: (
        None
        if method == "DELETE" or (blocked[0] and route.startswith("/controls/"))
        else value
    )
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs)
        run = api.do(
            "POST",
            "/tasks",
            dict(
                client_key=uuid4().hex,
                target_id=row["target_id"],
                input="lost cleanup receipt fixture",
                session_mode="single",
            ),
            202,
        )
        assert complete(api, run["id"])["run"]["execution"] == "succeeded"
        blocked[0] = False
        ledger = str(path) + ".xiyue-ledger.sqlite3"
        end = time.monotonic() + 12
        active = 1
        while active and time.monotonic() < end:
            with sqlite3.connect(ledger) as db:
                active = db.execute(
                    "SELECT count(*) FROM sessions WHERE active=1"
                ).fetchone()[0]
            if active:
                time.sleep(0.1)
        assert active == 0 and not rig.sessions
        assert len([1 for _, method, _ in rig.calls if method == "DELETE"]) == 1


def test_legacy_idempotent_receipt_does_not_need_device(migrated, resident_wire, certs):
    env, path = migrated
    rig = resident_wire
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs)
        dataset = api.post("/datasets", {"name": "legacy synthetic"})
        case = api.case(dataset["id"], ["任意旧接口用例"])
        metric = api.post(
            "/metrics",
            {"name": "synthetic exact", "rule": {"kind": "exact", "value": "8"}},
        )
        body = dict(
            target_id=row["target_id"],
            case_id=case["id"],
            metric_version_ids=[metric["id"]],
        )
        headers = {**api.headers, "Idempotency-Key": uuid4().hex}
        first = client.post(api.base + "/runs", json=body, headers=headers)
        assert first.status_code == 201, first.text
        rid = first.json()["data"]["id"]
        before = len(rig.calls)
        rig.filter = lambda *_: None
        again = client.post(api.base + "/runs", json=body, headers=headers)
        assert again.status_code == 201 and again.json()["data"]["id"] == rid
        assert len(rig.calls) == before and len(rig.posted) == 1


def test_unknown_outcome_reclaimed_without_rewriting_result(
    migrated, resident_wire, certs
):
    env, path = migrated
    rig = resident_wire
    rig.resource_unknown = True
    with server(env, path) as client:
        api = API(client)
        row = connect(api, rig, certs)
        run = api.do(
            "POST",
            "/tasks",
            dict(
                client_key=uuid4().hex,
                target_id=row["target_id"],
                input="unknown cleanup fixture",
                session_mode="single",
            ),
            202,
        )
        report = complete(api, run["id"])
        assert report["run"]["execution"] == "unknown"
        end = time.monotonic() + 15
        while rig.sessions and time.monotonic() < end:
            time.sleep(0.1)
        assert not rig.sessions and len(rig.posted) == 1
        assert (
            len(
                [
                    1
                    for _, method, route in rig.calls
                    if method == "POST" and route.endswith("/cancel")
                ]
            )
            == 1
        )
        assert all(r["resource_state"] == "unknown" for r in rig.results.values())
        assert (
            api.do("GET", "/reports/tasks/" + run["id"])["run"]["execution"]
            == "unknown"
        )
        with sqlite3.connect(str(path) + ".xiyue-ledger.sqlite3") as db:
            assert db.execute("SELECT state FROM request_resources").fetchall() == [
                ("released",)
            ]
            assert db.execute("SELECT state FROM requests").fetchall() == [("unknown",)]
        # A known released historical unknown must not permanently prevent editing.
        api.do(
            "PUT",
            "/connections/" + row["id"],
            dict(
                name="renamed offline connection",
                adapter="xiyue.model",
                base_url=rig.url,
                environment="offline-fixture",
                credential_id=row["credential_id"],
            ),
        )
