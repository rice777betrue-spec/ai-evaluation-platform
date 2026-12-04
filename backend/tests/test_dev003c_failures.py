from test_http import migrated as migrated
from test_http import API, server
from test_dev003c_experiments import ready, fixture_pair, until


def test_regression_closed_loop(migrated):
    with server(*migrated) as c:
        a = API(c)
        body = fixture_pair(a)
        l, r = ready(a, body)
        result = a.do("GET", "/reports/tasks/" + l["run_id"])
        bad = next(x for x in result["cases"] if x["assessment"] == "failed")
        good = next(x for x in result["cases"] if x["assessment"] == "passed")
        a.do("POST", "/failures", {"result_id": good["id"]}, 409)
        f = a.post("/failures", {"result_id": bad["id"]})
        url = "/failures/" + f["id"]
        API(c).do("GET", url, expect=404)
        original = a.do("GET", url)["original"]
        d = result["snapshot"]["dataset_id"]
        prev = a.do("GET", "/dataset-versions/" + body["dataset_version_id"] + "/cases")
        a.do("POST", url + "/publish", dict(dataset_id=d, base_number=0), 409)
        v = a.post(url + "/publish", dict(dataset_id=d, base_number=1))
        assert (
            v["number"] == 2
            and a.do(
                "GET", "/dataset-versions/" + body["dataset_version_id"] + "/cases"
            )
            == prev
        )
        assert len(a.do("GET", "/dataset-versions/" + v["version_id"] + "/cases")) == 3
        a.do("PATCH", url, dict(state="fixed"), 409)
        a.do("PATCH", url, dict(state="pending", verified_cause="猜测"), 409)
        assert len(a.do("GET", "/tasks")) == 2
        request = dict(client_key="retry", inference={"temperature": 1})
        run = a.do("POST", url + "/regressions", request, 202)
        assert a.do("POST", url + "/regressions", request, 202) == run
        until(
            lambda: (
                a.do("GET", "/tasks/" + run["run_id"] + "/progress")["lifecycle"]
                == "completed"
            )
        )
        assert a.do("PATCH", url, dict(state="fixed"))["state"] == "fixed"
        x = a.do("GET", url)
        assert (
            x["original"] == original
            and x["regressions"][0]["cases"][0]["assessment"] == "passed"
            and x["experiments"][0]["id"] == l["id"]
        )
