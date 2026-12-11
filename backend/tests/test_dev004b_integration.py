"""HTTP → durable worker → approved local mTLS vectors → rules / local GEval → SQLite.

`real` in a wire fixture is the frozen protocol enum, never a device observation.
"""

import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic, sleep
from uuid import uuid4

import pytest
from app.adapters.xiyue.adapter import XiyueAdapter
from app.adapters.xiyue.bindings import resolve
from test_http import API, call, server
from test_http import migrated as migrated  # noqa: PLC0414 -- re-export the pytest fixture
from xiyue_fixture import MSG
from xiyue_fixture import certs as certs  # noqa: PLC0414 -- re-export the pytest fixture
from xiyue_fixture import wire as wire  # noqa: PLC0414 -- re-export the pytest fixture


def environment(migrated, wire, **extra):
    env, db = migrated
    return {
        **env,
        "AI_EVAL_XIYUE_BINDINGS": str(wire.file),
        "AI_EVAL_JUDGE_AUTHORIZED": "0",
        "AI_EVAL_JUDGE_ORIGINS": "",
        "AI_EVAL_JUDGE_LAN_ORIGINS": "",
        "AI_EVAL_JUDGE_APPROVAL_FILE": "",
        "AI_EVAL_JUDGE_PAIR_FILE": "",
        "DEEPEVAL_TELEMETRY_OPT_OUT": "1",
        "OTEL_SDK_DISABLED": "true",
        **extra,
    }, db


def bind(api, wire, mode):
    row = wire.bind(api.project["id"], mode)
    register = {
        "name": "只用于离线验证 " + mode,
        "adapter": row["adapter"],
        "binding_id": row["target_id"],
    }
    target = api.post("/targets", register)
    assert target["id"] == row["target_id"] and api.post("/targets", register) == target
    return row, target["id"]


def task(api, target, **options):
    body = {"target_id": target, "client_key": uuid4().hex, **options}
    return api.do("POST", "/tasks", body, 202)["id"]


def finished(api, rid):
    end = monotonic() + 95
    while monotonic() < end:
        life = api.do("GET", f"/tasks/{rid}/progress")["lifecycle"]
        if life in ("completed", "failed", "interrupted", "stopped"):
            assert life == "completed", life
            return api.do("GET", f"/reports/tasks/{rid}")
        sleep(0.04)
    pytest.fail("local fixture did not finish within deadline")


def metric(api, kind, value, **extras):
    return api.post(
        "/metrics",
        {
            "name": "离线评分标准 " + str(value),
            "rule": dict(kind=kind, value=value, **extras),
        },
    )["id"]


def dataset(api, cases):
    ds = api.post("/datasets", {"name": "仅合成样例"})
    return api.post(f"/datasets/{ds['id']}/versions", {"cases": cases})


def test_project_registration_instant_mapping_and_lifecycle(migrated, wire):
    with server(*environment(migrated, wire)) as client:
        a, other = API(client), API(client)
        assert a.do("GET", "/xiyue-bindings") == []
        row, tid = bind(a, wire, "business")
        (catalog,) = a.do("GET", "/xiyue-bindings")
        assert set(catalog) == {
            "name",
            "id",
            "adapter",
            "revision",
            "environment",
            "expected_manifest_id",
        }
        assert other.do("GET", "/xiyue-bindings") == []
        before = len(wire.calls)
        other.do(
            "POST",
            "/targets",
            {"adapter": row["adapter"], "binding_id": tid, "name": "foreign"},
            409,
        )
        other.do("GET", f"/targets/{tid}/capabilities", expect=404)
        a.do(
            "POST",
            "/targets",
            {"adapter": "xiyue.model", "binding_id": tid, "name": "wrong mode"},
            409,
        )
        a.do(
            "POST", "/targets", {"adapter": "xiyue.business", "name": "no binding"}, 422
        )
        assert len(wire.calls) == before
        caps = a.do("GET", f"/targets/{tid}/capabilities")
        assert (
            caps["mode"] == "business"
            and caps["source"] == "real"
            and caps["suggested_timeout_ms"] == 8000
        )
        assert (
            a.do("GET", f"/targets/{tid}/health")["version"]["manifest"]
            == wire.manifests["business"]
        )
        rule = metric(a, "behavior", "xy.light.command.off", state="completed")
        gap = metric(a, "behavior", "xy.memory.delete", state="completed")
        skipped = metric(a, "behavior", "xy.llm.generate", state="completed")
        parts = {
            "target_id": tid,
            "input": "合成：关灯",
            "metric_version_ids": [rule, gap, skipped],
            "client_key": "once",
        }
        a.do("POST", "/tasks", {**parts, "config": {"system_prompt": "no"}}, 422)
        a.do("POST", "/tasks", {**parts, "input": "a\u0000b"}, 422)
        assert all(m == "GET" for _, m, _ in wire.calls)
        rid = a.do("POST", "/tasks", parts, 202)["id"]
        assert a.do("POST", "/tasks", parts, 202)["id"] == rid
        a.do("POST", "/tasks", {**parts, "input": "different"}, 409)
        a.do("POST", "/tasks", {**parts, "timeout_ms": 1000}, 409)
        a.do("POST", "/tasks", {**parts, "require_trace": False}, 409)
        first = finished(a, rid)
        (t,) = first["cases"][0]["turns"]
        ext = t["extensions"]["xiyue"]
        (q,) = wire.posted
        assert (
            t["output"] == MSG["business-off-result"]["output"]
            and t["execution"] == "succeeded"
        )
        assert {s["metric_version_id"]: s["status"] for s in t["scores"]} == {
            rule: "passed",
            gap: "insufficient_evidence",
            skipped: "failed",
        }
        assert (
            t["trace"]["id"]
            != t["trace"]["adapter_trace_id"]
            == wire.results["business", q["request_id"]]["trace_id"]
        )
        assert (q["run_id"], q["case_id"], q["turn_id"]) == (
            rid,
            first["cases"][0]["id"],
            1,
        )
        assert (
            ext["generation"] == 1
            and ext["session_id"] == q["session_id"]
            and ext["request_id"] == q["request_id"]
        )
        assert (
            ext["device_duration_ms"] == 12.5
            and t["evidence"] == "observed"
            and t["duration_ms"] is not None
        )
        assert (
            q["require_trace"]
            and 0
            < q["remaining_ms"]
            <= first["snapshot"]["request"]["timeout_ms"]
            == 8000
        )
        spans = a.do("GET", f"/traces/{t['trace']['id']}/spans")
        assert all(s["trace_id"] == t["trace"]["id"] for s in spans)
        other.do("GET", f"/traces/{t['trace']['id']}/spans", expect=404)
        other.do("GET", f"/reports/tasks/{rid}", expect=404)
        rid2 = task(a, tid, input="合成的下一轮", previous_run_id=rid)
        second = finished(a, rid2)
        q2 = wire.posted[-1]
        assert (
            len(wire.posted) == 2
            and q2["session_id"] == q["session_id"]
            and q2["generation"] == 1
            and q2["turn_id"] == 2
        )
        assert (
            q["case_id"] != q2["case_id"]
            and q2["request_id"] != q["request_id"]
            and second["run"]["assessment"] == "not_applicable"
            and not second["cases"][0]["turns"][0]["scores"]
        )
        other.do("POST", f"/tasks/{rid2}/end-conversation", {}, 404)
        a.do("POST", f"/tasks/{rid}/end-conversation", {}, 409)
        for _ in range(2):
            assert a.do("POST", f"/tasks/{rid2}/end-conversation", {}) == {
                "closed": True
            }
        assert not wire.sessions and sum(m == "DELETE" for _, m, _ in wire.calls) == 1
        a.do(
            "POST",
            "/tasks",
            {
                "target_id": tid,
                "client_key": "closed",
                "previous_run_id": rid2,
                "input": "no replay",
            },
            409,
        )
        assert len(wire.posted) == 2


def test_batch_legacy_and_source_separation(migrated, wire):
    with server(*environment(migrated, wire)) as client:
        a = API(client)
        _, business = bind(a, wire, "business")
        _, model = bind(a, wire, "model")
        data = dataset(
            a,
            [
                {"name": "A", "turns": ["样例一", "追问"]},
                {"name": "B", "turns": ["样例二"]},
            ],
        )
        ids = [c["id"] for c in data["cases"]]
        args = {
            "dataset_version_id": data["id"],
            "metric_version_ids": [
                metric(a, "behavior", "xy.llm.generate", state="completed")
            ],
        }
        rep = finished(a, task(a, model, **args))
        assert rep["stats"]["passed"] == 2
        assert len({q["session_id"] for q in wire.posted}) == 2 and not wire.sessions
        for case in rep["cases"]:
            assert {t["extensions"]["xiyue"]["session_id"] for t in case["turns"]} == {
                q["session_id"] for q in wire.posted if q["case_id"] == case["case_id"]
            }
            for t in case["turns"]:
                names = {s["name"] for s in t["trace"]["spans"]}
                assert "xy.llm.generate" in names and not any(
                    n.startswith(("xy.light.", "xy.memory.", "xy.route")) for n in names
                )
        legacy = {
            "target_id": business,
            "case_id": ids[1],
            "metric_version_ids": [metric(a, "contains", "关灯")],
            "require_isolation": False,
        }
        calls = len(wire.calls)
        a.do(
            "POST", "/runs", legacy, 422
        )  # An unkeyed legacy retry could control the lamp twice.
        key = uuid4().hex

        def submit(body, expected=201):
            return call(
                client,
                "POST",
                a.base + "/runs",
                body,
                {**a.headers, "Idempotency-Key": key},
                expected,
            )

        submit({**legacy, "config": {"inference": {"temperature": 1}}}, 422)
        assert len(wire.calls) == calls
        run = submit(legacy)
        operations = list(wire.calls)
        assert submit(legacy)["id"] == run["id"]
        submit({**legacy, "case_id": ids[0]}, 409)
        assert wire.calls == operations
        assert (
            run["execution"] == "succeeded"
            and wire.posted[-1]["require_isolation"]
            and not wire.sessions
        )
        mock = a.post("/targets", {"name": "原模拟器", "adapter": "mock.llm"})["id"]
        finished(a, task(a, mock, input="mock only"))
        scopes = a.do("GET", "/overview")
        assert scopes["tasks"] == 3 and {
            k: v["planned"] for k, v in scopes["quality_by_source"].items()
        } == {"mock": 1, "xiyue.model": 2, "xiyue.business": 1}
        assert len(wire.posted) == 4 and all(q["require_trace"] for q in wire.posted)


def test_geval_authorized_projection_and_frozen_rescore(migrated, wire):
    seen = []

    class Judge(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            assert self.path.endswith("/chat/completions")
            seen.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))[
                    "messages"
                ][0]["content"]
            )
            body = json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {"score": 8, "reason": "offline synthetic judgment"}
                                )
                            }
                        }
                    ]
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Judge) as judge:
        thread = threading.Thread(target=judge.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{judge.server_port}"
            env, path = environment(
                migrated,
                wire,
                AI_EVAL_JUDGE_AUTHORIZED="1",
                AI_EVAL_PROJECT_JUDGE_ONLY="0",
                AI_EVAL_JUDGE_MODEL="local-global-test",
                AI_EVAL_JUDGE_PORT=str(judge.server_port),
                AI_EVAL_JUDGE_ORIGINS=url,
            )
            with server(env, path) as client:
                a = API(client)
                _, tid = bind(a, wire, "model")
                global_only = metric(a, "ai_geval", "整体符合", threshold=0.5)
                first = task(
                    a, tid, input="SYNTHETIC-HISTORY", metric_version_ids=[global_only]
                )
                r = finished(a, first)
                assert (
                    r["cases"][0]["turns"][0]["scores"][0]["status"] == "unscored"
                    and not seen
                )
                cfg = {
                    "endpoint": url,
                    "model": "offline-only",
                    "authorized": True,
                    "allow_history": True,
                    "allow_evidence": False,
                }
                a.do("PUT", "/judge-settings", cfg)
                mid = metric(
                    a,
                    "ai_geval",
                    "按材料判断",
                    threshold=0.5,
                    materials=["history", "evidence"],
                )
                denied = task(
                    a,
                    tid,
                    input="合成中间一轮",
                    previous_run_id=first,
                    metric_version_ids=[mid],
                )
                t = finished(a, denied)["cases"][0]["turns"][0]
                assert t["scores"][0]["status"] == "insufficient_evidence" and not seen
                a.do("PUT", "/judge-settings", {**cfg, "allow_evidence": True})
                rid = task(a, tid, input="SYNTHETIC-CURRENT", previous_run_id=denied)
                t = finished(a, rid)["cases"][0]["turns"][0]
                ext = t["extensions"]["xiyue"]
                n = len(wire.calls)
                with sqlite3.connect(path) as db:
                    frozen = json.loads(
                        db.execute(
                            "SELECT material_snapshot FROM turn_results WHERE id=?",
                            (t["id"],),
                        ).fetchone()[0]
                    )
                assert (
                    len(frozen["history"]) == 2
                    and frozen["evidence"]
                    and all(
                        set(e) == {"name", "state", "source", "evidence"}
                        for e in frozen["evidence"]
                    )
                )
                for _ in range(2):
                    s = a.do("POST", f"/tasks/{rid}/scores", {"metric_version_id": mid})
                    assert s["status"] == "passed" and s["provider"] == "deepeval", s
                assert (
                    len(seen) == 1
                    and "SYNTHETIC-HISTORY" in seen[0]
                    and "SYNTHETIC-CURRENT" in seen[0]
                    and "xy.llm.generate" in seen[0]
                )
                assert not any(
                    v in seen[0]
                    for v in [
                        ext["session_id"],
                        ext["request_id"],
                        ext["manifest_id"],
                        "output_bytes",
                        "backend_input_verified",
                    ]
                )
                now = a.do("GET", f"/reports/tasks/{rid}")["cases"][0]["turns"][0]
                assert (
                    now["trace"] == t["trace"]
                    and now["output"] == t["output"]
                    and len(wire.calls) == n
                )
        finally:
            judge.shutdown()
            thread.join(2)


@pytest.mark.parametrize(
    "local_drift", [True, False], ids=["binding-revision", "device-manifest"]
)
def test_drift_between_enqueue_and_dispatch(migrated, wire, local_drift):
    with server(*environment(migrated, wire)) as client:
        a = API(client)
        _, business = bind(a, wire, "business")
        row, model = bind(a, wire, "model")
        entered, release = threading.Event(), threading.Event()

        def block(method, route, response):
            if method == "POST" and route == "/requests" and not release.is_set():
                entered.set()
                release.wait(12)
            return response

        wire.filter = block
        try:
            active = task(a, business, input="阻塞的合成测试")
            assert entered.wait(5)
            waiting = task(a, model, input="不得因排队而变更实际版本")
            assert a.do("GET", f"/tasks/{waiting}/progress")["lifecycle"] == "queued"
            if local_drift:
                row["revision"] = "r2"
                wire.save()
            else:
                wire.manifests["model"] = {
                    **wire.manifests["model"],
                    "weights_sha256": "b" * 64,
                }
        finally:
            release.set()
        assert finished(a, active)["run"]["execution"] == "succeeded"
        assert finished(a, waiting)["run"]["execution"] == "rejected"
        assert (
            all(m == "GET" for owner, m, _ in wire.calls if owner == "model")
            and len(wire.posted) == 1
        )


def test_interruption_reconciles_without_replay(migrated, wire, monkeypatch):
    env, path = environment(migrated, wire)
    entered, release = threading.Event(), threading.Event()

    def lose(method, route, response):
        if method == "POST" and route == "/requests":
            entered.set()
            release.wait(15)
        return response

    wire.filter = lose
    try:
        with server(env, path) as client:
            a = API(client)
            project = a.project
            row, tid = bind(a, wire, "business")
            rid = task(a, tid, input="重启边界合成样例")
            assert entered.wait(5)
            assert a.do("GET", f"/tasks/{rid}/progress")["lifecycle"] == "running"
        # This terminates ONLY the disposable uvicorn test process. Synthetic product kept its receipt.
    finally:
        release.set()
    with server(env, path) as client:
        a = API(client, project)
        r = a.do("GET", f"/reports/tasks/{rid}")
        assert (r["run"]["lifecycle"], r["run"]["execution"]) == (
            "interrupted",
            "unknown",
        ) and not r["cases"][0]["turns"]
        a.do(
            "POST",
            "/tasks",
            {"target_id": tid, "input": "no replay", "client_key": "next"},
            409,
        )
        monkeypatch.setenv("AI_EVAL_DB", str(path))
        adapter = XiyueAdapter(resolve(project["id"], tid, row["adapter"]))
        receipts = adapter.book.by_run(rid)
        assert len(receipts) == 1 and receipts[0]["state"] == "sent"
        n = len(wire.calls)
        assert adapter.read_request(receipts[0]["id"]).status == "succeeded"
        assert all(m == "GET" for _, m, _ in wire.calls[n:])
        assert len(wire.posted) == 1
        assert a.do("GET", f"/reports/tasks/{rid}") == r
        adapter.end_if_active(receipts[0]["sid"])
        assert not wire.sessions


def test_real_comparison_follows_artifact_not_model_label(migrated, wire):
    with server(*environment(migrated, wire)) as client:
        a = API(client)
        row, tid = bind(a, wire, "model")
        data = dataset(a, [{"name": "相同用例", "turns": ["相同输入"]}])
        mid = metric(a, "contains", "合成")
        args = {"dataset_version_id": data["id"], "metric_version_ids": [mid]}
        mf = wire.manifests["model"]

        def record(target):
            rid = task(a, target, **args)
            report = finished(a, rid)
            assert report["run"]["execution"] == "succeeded"
            exp = a.post(
                "/experiments", {"run_id": rid, "name": "离线对比", "variable": "model"}
            )
            return exp["id"], report

        def rotate(rev, **changes):
            wire.manifests["model"] = {
                **wire.manifests["model"],
                **changes,
                "manifest_id": f"model-{rev}",
            }
            file = wire.tmp / f"manifest-{rev}.json"
            file.write_text(json.dumps(wire.manifests["model"]), encoding="utf8")
            row.update(revision=rev, manifest_file=str(file))
            wire.save()
            a.do("GET", f"/targets/{tid}/health")

        base, _r0 = record(tid)
        rotate("r2", weights_sha256="c" * 64)
        new, _ = record(tid)
        diff = a.do("GET", f"/comparisons/{base}/{new}")
        assert diff["attributable"], diff["warnings"]
        assert diff["left"]["snapshot"]["target"]["xiyue"]["manifest"] == mf
        rotate("r3", model_id="renamed-only")
        renamed, _ = record(tid)
        assert not a.do("GET", f"/comparisons/{new}/{renamed}")["attributable"]
        rotate("r4", weights_sha256="d" * 64)
        wire.filter = lambda m, path, v: (
            (410, MSG["foreign-id"]) if path.startswith("/traces/") else v
        )
        no_trace, report = record(tid)
        assert (
            report["cases"][0]["turns"][0]["trace"] is None
            and not a.do("GET", f"/comparisons/{base}/{no_trace}")["attributable"]
        )
        mock = a.post("/targets", {"adapter": "mock.llm", "name": "mock intact"})["id"]
        mock_exp, _ = record(mock)
        assert not a.do("GET", f"/comparisons/{base}/{mock_exp}")["attributable"]
