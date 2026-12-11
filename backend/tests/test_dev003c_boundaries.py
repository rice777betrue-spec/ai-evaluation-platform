"""0007 backup, manual-only egress and ambiguous outcomes at the HTTP boundary."""

import json, sqlite3, hashlib, os
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4
from test_http import migrated as migrated
from test_http import API, ROOT, server, command
from test_dev003c_experiments import ready, fixture_pair, until


def test_copy_0007(tmp_path):
    old = tmp_path / "accepted-b.sqlite"
    new = tmp_path / "candidate-c.sqlite"
    env = dict(os.environ, AI_EVAL_DB=str(old), PYTHONPATH=str(ROOT / "backend"))
    command(env, "alembic", "upgrade", "0007")
    with closing(sqlite3.connect(old)) as src:
        src.execute("pragma foreign_keys=on")
        src.execute(
            "insert into projects(id,name,token_hash,archived,judge_settings) values(?,?,?,?,?)",
            ("p", "B", "hash", 0, '{"authorized":false,"number":7}'),
        )
        src.execute(
            "insert into prompts(id,project_id,name,draft) values(?,?,?,?)",
            ("q", "p", "baseline", "draft"),
        )
        src.execute(
            "insert into prompt_versions(id,project_id,prompt_id,number,content) values(?,?,?,?,?)",
            ("v", "p", "q", 1, "published"),
        )
        src.commit()
        with closing(sqlite3.connect(new)) as dst:
            src.backup(dst)
    digest = hashlib.sha256(old.read_bytes()).digest()
    command(dict(env, AI_EVAL_DB=str(new)), "alembic", "upgrade", "head")
    with closing(sqlite3.connect(old)) as src, closing(sqlite3.connect(new)) as dst:
        for (t,) in src.execute(
            "select name from sqlite_master where type='table' and name!='alembic_version'"
        ):
            old_rows=src.execute(f'select * from {t}')
            columns=','.join(chr(34)+col[0].replace(chr(34),chr(34)*2)+chr(34) for col in old_rows.description)
            assert old_rows.fetchall()==dst.execute(f'select {columns} from {t}').fetchall()
        assert dst.execute('select profile from projects').fetchall()==[(None,)]
        assert dst.execute("select version_num from alembic_version").fetchone() == (
            "0013",
        )
        assert not dst.execute("pragma foreign_key_check").fetchall()
    assert hashlib.sha256(old.read_bytes()).digest() == digest


def test_ungraded_and_frozen_history(migrated):
    with server(*migrated) as c:
        a = API(c)
        body = fixture_pair(a)
        l, r = ready(a, body)
        metric = a.post(
            "/metrics",
            dict(
                name="No judge",
                rule=dict(kind="ai_geval", threshold=0.5, value="quality"),
            ),
        )
        body.update(client_key=uuid4().hex, metric_version_ids=[metric["id"]])
        l2, _ = ready(a, body)
        v = a.do("GET", f"/comparisons/{l['id']}/{l2['id']}")
        assert not v["attributable"] and "指标版本不一致" in v["warnings"]
        assert all(
            x["transition"] == "other" and x["states"][1] == "unscored"
            for x in v["rows"]
        )
        assert (
            v["right"]["stats"]["failed"] == 0
            and v["right"]["stats"]["pass_rate"] is None
            and v["right"]["stats"]["coverage"] == 0
        )
        a.do("POST", "/failures", dict(result_id=v["right"]["cases"][0]["id"]), 409)
        # Freeze before explicitly adding a new score to a saved instant reply.
        task = a.do(
            "POST",
            "/tasks",
            dict(target_id=body["a"]["target_id"], input="hello", client_key="instant"),
            202,
        )
        rid = task["id"]
        until(lambda: a.do("GET", f"/tasks/{rid}/progress")["lifecycle"] == "completed")
        ex = a.post("/experiments", dict(name="最初状态", variable="model", run_id=rid))
        path = f"/comparisons/{ex['id']}/{l['id']}"
        frozen = a.do("GET", path)["left"]
        a.do(
            "POST",
            f"/tasks/{rid}/scores",
            dict(metric_version_id=v["left"]["snapshot"]["metrics"][0]["version_id"]),
        )
        assert (
            a.do("GET", path)["left"] == frozen
            and a.do("GET", "/reports/tasks/" + rid)["metrics"] != frozen["metrics"]
        )


def test_manual_summary_data_boundary(migrated):
    seen = []

    class Stub(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            seen.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                b'{"choices":[{"message":{"content":"synthetic protocol response"}}]}'
            )

    env, path = migrated
    with ThreadingHTTPServer(("127.0.0.1", 0), Stub) as stub:
        t = Thread(target=stub.serve_forever, daemon=True)
        t.start()
        url = f"http://127.0.0.1:{stub.server_port}"
        try:
            with server(
                dict(
                    env,
                    AI_EVAL_JUDGE_ORIGINS=url + ",https://uncontacted.example",
                    AI_EVAL_PUBLIC_MATERIAL_HASHES="",
                ),
                path,
            ) as c:
                a = API(c)
                l, r = ready(a, fixture_pair(a))
                path = "/reports/tasks/" + l["run_id"]
                original = a.do("GET", path)
                cfg = dict(endpoint=url, model="fixture", authorized=True)
                a.do("PUT", "/judge-settings", cfg)
                assert (
                    not seen
                    and a.do("POST", path + "/summary", {})["summary"]
                    == "synthetic protocol response"
                )
                assert len(seen) == 1 and seen[0]["model"] == "fixture"
                assert json.loads(seen[0]["messages"][1]["content"]) == [
                    original["stats"]
                ]
                assert "HELLO" not in json.dumps(seen) and a.project[
                    "token"
                ] not in json.dumps(seen)
                a.do(
                    "PUT",
                    "/judge-settings",
                    dict(cfg, endpoint="https://uncontacted.example"),
                )
                assert "逐包" in a.do("POST", path + "/summary", {})["reason"]
                a.do("PUT", "/judge-settings", dict(cfg, authorized=False))
                assert (
                    not a.do("POST", path + "/summary", {})["available"]
                    and len(seen) == 1
                    and a.do("GET", path) == original
                )
        finally:
            stub.shutdown()
            t.join()


def test_transition_matrix():
    from app.api.experiments import quality_transition

    def case(assessment, execution="succeeded"):
        return dict(assessment=assessment, execution=execution)

    for left in ("passed", "failed"):
        for right in ("passed", "failed"):
            assert quality_transition(case(left), case(right)) == left + "_" + right
        for other in [
            None,
            case("unscored"),
            case("insufficient_evidence"),
            case("judge_unknown"),
            case("scoring_error"),
            case("not_applicable"),
            case("passed", "unknown"),
            case("failed", "failed"),
            case("not_applicable", "rejected"),
        ]:
            assert (
                quality_transition(case(left), other)
                == quality_transition(other, case(left))
                == "other"
            )
