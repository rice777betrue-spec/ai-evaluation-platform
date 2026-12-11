"""Real loopback HTTP + real Alembic + fresh SQLite; no project tokens in logs."""

import os
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]


def command(env, *args):
    return subprocess.run(
        [sys.executable, "-m", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture
def migrated(tmp_path):
    path = tmp_path / "acceptance.sqlite"
    env = {
        **os.environ,
        "AI_EVAL_DB": str(path),
        "PYTHONPATH": os.pathsep.join([str(ROOT / "backend"), *([str(ROOT / "tools/offline_cert_guard")] if os.environ.get("CERT_OFFLINE_LOOPBACK_ONLY")=="1" else [])]),
        "PYTHONUTF8": "1",
    }
    command(env, "alembic", "upgrade", "head")
    print("Fresh DB revision:", command(env, "alembic", "current"))
    with sqlite3.connect(path) as db:
        tables = db.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name!='alembic_version'"
        ).fetchone()[0]
        assert tables == 21
    return env, path


@contextmanager
def server(env, path, app="app.main:app"):
    # Uvicorn selects its own free loopback port. Only terminate our own Popen handle.
    log = path.parent / "server.log"
    with log.open("w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                app,
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--no-access-log",
            ],
            env=env,
            cwd=ROOT,
            stdout=out,
            stderr=out,
        )
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                msg = log.read_text(encoding="utf-8", errors="replace")
                port = re.search(r"Uvicorn running on http://127\.0\.0\.1:(\d+)", msg)
                if port:
                    break
                if proc.poll() is not None:
                    pytest.fail("Test server failed: " + msg[-2000:])
                time.sleep(0.05)
            else:
                pytest.fail("Test server startup timed out")
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port[1]}", trust_env=False, timeout=10
            ) as client:
                assert client.get("/api/v1/health").json()["data"]["status"] == "ok"
                yield client
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


class API:
    def __init__(self, c, project=None):
        self.c = c
        self.project = project or call(
            c, "POST", "/api/v1/projects", {"name": "synthetic demo"}
        )
        self.base = "/api/v1/projects/" + self.project["id"]
        self.headers = {"Authorization": "Bearer " + self.project["token"]}

    def do(self, method, path, body=None, expect=200):
        return call(self.c, method, self.base + path, body, self.headers, expect)

    def post(self, path, body):
        return self.do("POST", path, body, 201)

    def case(self, did, turns):
        return self.post(
            f"/datasets/{did}/versions",
            {"cases": [{"name": "synthetic", "turns": turns}]},
        )["cases"][0]


def call(c, method, path, body=None, headers=None, expect=None):
    r = c.request(method, path, json=body, headers=headers)
    assert r.status_code == (expect if expect is not None else 201), (
        r.status_code,
        r.text[:300],
    )
    value = r.json()
    assert set(value) == {"data", "error"}
    if r.status_code < 400:
        assert value["error"] is None
        return value["data"]
    assert value["data"] is None and value["error"]["code"]
    return value["error"]


def test_migration_cycle(migrated):
    env, path = migrated
    command(env, "alembic", "downgrade", "base")
    command(env, "alembic", "upgrade", "head")
    print(command(env, "alembic", "check"))
    with sqlite3.connect(path) as db:
        assert db.execute("pragma foreign_key_check").fetchall() == []


def test_http_closures_isolation_restart(migrated):
    env, path = migrated
    with server(env, path) as c:
        assert (
            c.get("/docs").status_code == 200
            and "/docs-assets/swagger-ui-bundle.js" in c.get("/docs").text
        )
        for f in ("swagger-ui-bundle.js", "swagger-ui.css"):
            assert c.get("/docs-assets/" + f).status_code == 200
        import json

        assert c.get("/openapi.json").json() == json.loads(
            (ROOT / "docs/openapi.json").read_text(encoding="utf-8")
        )
        a, b = API(c), API(c)
        project = a.project
        assert a.do("PATCH", "", {"name": "renamed"})["name"] == "renamed"
        call(c, "GET", a.base, expect=401)
        call(c, "GET", a.base, headers=b.headers, expect=404)
        assert [
            p["id"]
            for p in call(c, "GET", "/api/v1/projects", headers=b.headers, expect=200)
        ] == [b.project["id"]]
        d = a.post("/datasets", {"name": "demo"})["id"]
        metrics = {}
        for kind, v, state in [
            ("contains", "hello", None),
            ("exact", "remembered", None),
            ("behavior", "synthetic_lookup", "completed"),
            ("behavior", "tool_internal_evidence", "completed"),
        ]:
            metrics[v] = a.post(
                "/metrics",
                {
                    "name": v,
                    "rule": {
                        "kind": kind,
                        "value": v,
                        "state": state,
                        **({"turn": 2} if kind == "exact" else {}),
                    },
                },
            )
        runs = []
        for key, inputs, operand in [
            ("mock.llm", ["hello"], "hello"),
            ("mock.business", ["remember remembered", "recall"], "remembered"),
            ("mock.agent", ["hello"], "synthetic_lookup"),
        ]:
            t = a.post("/targets", {"name": key, "adapter": key})
            cap = a.do("GET", f"/targets/{t['id']}/capabilities")
            assert cap["source"] == "mock"
            case = a.case(d, inputs)
            body = {
                "case_id": case["id"],
                "metric_version_ids": [metrics[operand]["id"]],
                "target_id": t["id"],
            }
            run = a.post("/runs", body)
            runs.append(run)
            assert (run["execution"], run["assessment"], run["source"]) == (
                "succeeded",
                "passed",
                "mock",
            )
            cr = a.do("GET", f"/runs/{run['id']}/case-results")[0]
            detail = a.do("GET", f"/case-results/{cr['id']}")
            turns = detail["turns"]
            assert len(turns) == len(inputs)
            assert all(
                turn["source"] == "mock" and turn["duration_ms"] >= 0 for turn in turns
            )
            assert turns[-1]["scores"][0]["status"] == "passed"
            if key == "mock.business":
                assert (
                    turns[-1]["output"] == "remembered"
                    and turns[0]["scores"][0]["status"] == "not_applicable"
                )
            trace = turns[-1]["trace"]
            if cap["trace"]:
                tid = trace["id"]
                assert a.do("GET", f"/traces/{tid}")["case_id"] == case["id"]
                spans = a.do("GET", f"/traces/{tid}/spans")
                assert spans and all(
                    x["duration_ms"] is None and x["started_at"] is None for x in spans
                )
                assert all(x["span_type"] != "unknown" for x in spans)
                b.do("GET", f"/traces/{tid}/spans", expect=404)
            else:
                assert trace is None and turns[-1]["evidence"] == "unavailable"
            print(
                key,
                run["execution"],
                run["assessment"],
                "turns=",
                len(turns),
                "trace=",
                bool(trace),
                "source=",
                run["source"],
            )
            b.do("GET", f"/case-results/{cr['id']}", expect=404)
            b.do("GET", f"/runs/{run['id']}", expect=404)
            if key == "mock.business":
                rejected = a.post("/runs", {**body, "config": {"system_prompt": "no"}})
                assert (
                    rejected["execution"] == "rejected"
                    and rejected["assessment"] == "not_applicable"
                )
        # Foreign references with a valid token & own URL must also fail, not just path-substitution.
        bt = b.post("/targets", {"name": "other", "adapter": "mock.agent"})
        bd = b.post("/datasets", {"name": "other"})
        bc = b.case(bd["id"], ["hello"])
        bm = b.post(
            "/metrics", {"name": "other", "rule": {"kind": "exact", "value": "x"}}
        )
        for changes in (
            {"target_id": bt["id"]},
            {"case_id": bc["id"]},
            {"metric_version_ids": [bm["id"]]},
        ):
            a.do("POST", "/runs", {**body, **changes}, 404)
        a.do("GET", f"/dataset-versions/{bc['version_id']}/cases", expect=404)
        a.do(
            "POST",
            "/metrics",
            {"name": "invalid", "rule": {"kind": "regex", "value": "("}},
            422,
        )
        a.do(
            "POST",
            "/targets",
            {"name": "no real adapter", "adapter": "http://example.invalid"},
            422,
        )
        missing = a.post(
            "/runs",
            {**body, "metric_version_ids": [metrics["tool_internal_evidence"]["id"]]},
        )
        assert missing["assessment"] == "insufficient_evidence"
        for inp, expected in [("fail-tool", "failed"), ("lose-receipt", "unknown")]:
            lost = a.case(d, [inp, "must not dispatch"])
            rr = a.post("/runs", {**body, "case_id": lost["id"]})
            assert rr["execution"] == expected and rr["assessment"] == "not_applicable"
            cc = a.do("GET", f"/runs/{rr['id']}/case-results")[0]
            tt = a.do("GET", f"/case-results/{cc['id']}")["turns"]
            assert (
                len(tt) == 1
                and tt[0]["scores"][0]["status"] == "not_applicable"
                and tt[0]["error"]
            )
        a.post(
            "/metrics/" + metrics[operand]["metric_id"] + "/versions",
            {"kind": "contains", "value": "different"},
        )
        a.post(f"/datasets/{d}/versions", {"cases": []})
        first = runs[-1]
        assert a.do("GET", f"/runs/{first['id']}") == first
        a.do("POST", "/archive")
        a.do("POST", "/runs", body, 409)
        print(
            "Archive, version snapshots, authentication and cross-project references verified"
        )
    with server(env, path) as c:
        a = API(c, project)
        assert a.do("GET", f"/runs/{first['id']}") == first
        assert a.do("GET", f"/case-results/{cr['id']}") == detail
        assert a.do("GET", f"/traces/{tid}/spans") == spans
        print("Restart: same run snapshot, scores, trace and spans recovered via HTTP")
    with sqlite3.connect(path) as db:
        assert db.execute("pragma foreign_key_check").fetchall() == []
        assert (
            db.execute(
                "select token_hash from projects where id=?", (project["id"],)
            ).fetchone()[0]
            != project["token"]
        )
        # Interrupted execution marker, not a simulated model result.
        db.execute("update runs set execution='running' where id=?", (first["id"],))
        db.execute(
            "update case_results set execution='running' where run_id=?", (first["id"],)
        )
        db.commit()
    with server(env, path) as c:
        a = API(c, project)
        restored = a.do("GET", f"/runs/{first['id']}")
        assert (
            restored["execution"] == "unknown"
            and restored["assessment"] == "not_applicable"
        )
        assert a.do("GET", f"/case-results/{cr['id']}")["turns"] == detail["turns"]
        print("Interrupted run reconciled to unknown without additional turns")


def test_swagger_browser_try_it_out(migrated):
    """Optional if no installed Chromium is selected; does not install a browser."""
    executable = os.environ.get("AI_EVAL_BROWSER")
    if not executable:
        pytest.skip("Set AI_EVAL_BROWSER to an existing Chromium executable")
    from playwright.sync_api import sync_playwright

    env, path = migrated
    with server(env, path) as c, sync_playwright() as pw:
        with pw.chromium.launch(executable_path=executable, headless=True) as browser:
            page = browser.new_page()
            origin = str(c.base_url).rstrip("/")
            page.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.url.startswith(origin + "/")
                    else route.abort()
                ),
            )
            page.goto(origin + "/docs")
            block = page.locator(".opblock-post").filter(
                has=page.locator('.opblock-summary-path[data-path="/api/v1/projects"]')
            )
            block.locator(".opblock-summary").click()
            block.get_by_role("button", name="Try it out").click()
            block.locator("textarea").fill('{"name":"Swagger browser smoke"}')
            with page.expect_response(
                lambda r: (
                    r.url == origin + "/api/v1/projects" and r.request.method == "POST"
                )
            ) as resp:
                block.get_by_role("button", name="Execute").click()
            r = resp.value
            assert (
                r.status == 201 and r.json()["data"]["name"] == "Swagger browser smoke"
            )
            print(
                "Swagger UI: browser rendered local assets; Try it out -> POST project -> HTTP 201"
            )


