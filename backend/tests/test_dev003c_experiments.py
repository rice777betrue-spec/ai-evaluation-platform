from uuid import uuid4
from test_http import migrated as migrated
from test_http import API, server
from test_dev002_queue import until


def fixture_pair(a):
    t = a.post("/targets", dict(name="合成模型", adapter="mock.llm"))
    d = a.post("/datasets", dict(name="客服回归"))
    v = a.post(
        f"/datasets/{d['id']}/versions",
        dict(
            cases=[
                dict(name="确认语", turns=["hello"], references=["HELLO"]),
                dict(name="已大写输入", turns=["HELLO"]),
            ]
        ),
    )
    m = a.post(
        "/metrics", dict(name="大写确认语", rule=dict(kind="contains", value="HELLO"))
    )
    side = dict(target_id=t["id"], name="基线 · 原文")
    body = dict(
        client_key=uuid4().hex,
        dataset_version_id=v["id"],
        metric_version_ids=[m["id"]],
        variable="inference",
        a=side,
        b=dict(side, name="候选 · 大写", inference={"temperature": 1}),
    )
    return body


def ready(a, body):
    ex = a.post("/experiment-pairs", body)
    for e in ex:
        until(
            lambda: (
                a.do("GET", f"/tasks/{e['run_id']}/progress")["lifecycle"]
                == "completed"
            )
        )
    return ex


def test_pair_atomic_snapshot_and_isolation(migrated):
    with server(*migrated) as c:
        a = API(c)
        body = fixture_pair(a)
        a.do(
            "POST",
            "/experiment-pairs",
            dict(body, b=dict(body["b"], target_id="f" * 32)),
            404,
        )
        assert not a.do("GET", "/tasks")
        ex = ready(a, body)
        assert a.post("/experiment-pairs", body) == ex
        l, r = ex
        path = f"/comparisons/{l['id']}/{r['id']}"
        v = a.do("GET", path)
        assert v["attributable"] and sorted(x["transition"] for x in v["rows"]) == [
            "failed_passed",
            "passed_passed",
        ]
        assert {
            x["transition"]
            for x in a.do("GET", f"/comparisons/{r['id']}/{l['id']}")["rows"]
        } == {"passed_failed", "passed_passed"}
        hist = a.post(
            "/experiments", dict(run_id=l["run_id"], name="冻结", variable="model")
        )
        assert a.do("GET", f"/comparisons/{hist['id']}/{r['id']}")["warnings"]
        other = API(c)
        other.do("GET", path, expect=404)
        assert other.do("GET", "/experiments") == []
