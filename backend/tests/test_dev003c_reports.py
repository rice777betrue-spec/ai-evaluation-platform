from io import BytesIO
import json, os
from pathlib import Path
from openpyxl import load_workbook
from pypdf import PdfReader
from test_http import migrated as migrated
from test_http import API, server
from test_dev003c_experiments import fixture_pair, ready


def test_report_downloads_and_summary(migrated):
    with server(*migrated) as c:
        a = API(c)
        l, r = ready(a, fixture_pair(a))
        task = "/reports/tasks/" + l["run_id"]
        d = a.do("GET", task)
        assert d["stats"]["pass_rate"] == 0.5 and d["stats"]["coverage"] == 1
        assert sum(d["failure_types"].values()) == 1
        for route in (task, "/reports/comparisons/" + l["id"] + "/" + r["id"]):
            assert not a.do("POST", route + "/summary", {})["available"]
            assert API(c).do("GET", route + "/export/pdf", expect=404)
            for fmt in ("json", "pdf", "xlsx"):
                resp = c.get(a.base + route + "/export/" + fmt, headers=a.headers)
                assert (
                    resp.status_code == 200
                    and a.project["token"].encode() not in resp.content
                )
                if os.getenv("AI_EVAL_C_EXPORT_SAMPLES"):
                    directory = Path(os.environ["AI_EVAL_C_EXPORT_SAMPLES"])
                    directory.mkdir(parents=True, exist_ok=True)
                    (
                        directory
                        / (("task" if route == task else "comparison") + "." + fmt)
                    ).write_bytes(resp.content)
                if fmt == "json":
                    assert l["run_id"] in json.dumps(resp.json())
                if fmt == "pdf":
                    assert l["run_id"] in "".join(
                        page.extract_text()
                        for page in PdfReader(BytesIO(resp.content)).pages
                    )
                if fmt == "xlsx":
                    assert any(
                        l["run_id"] in str(v)
                        for sheet in load_workbook(
                            BytesIO(resp.content), read_only=True
                        )
                        for row in sheet.values
                        for v in row
                    )
        assert a.do("GET", task) == d
