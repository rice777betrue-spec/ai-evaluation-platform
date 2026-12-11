"""PRE-002B report regression. Only disposable local HTTP/mTLS + SQLite + Chromium.

Wire ``source=real`` is a contract enum in these fixtures, not a device observation.
PRE002B_EVIDENCE_DIR optionally retains *only* synthetic, allow-listed evidence.
"""

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright
from test_dev004b_integration import (
    API,
    bind,
    dataset,
    environment,
    finished,
    metric,
    server,
    task,
)
from test_http import migrated as migrated  # noqa: PLC0414
from xiyue_fixture import certs as certs, wire as wire  # noqa: PLC0414


@contextmanager
def viewer(migrated, wire):
    browser_exe = os.getenv("AI_EVAL_BROWSER")
    if not browser_exe:
        pytest.skip("Set AI_EVAL_BROWSER to an installed Chromium")
    with server(*environment(migrated, wire)) as client, sync_playwright() as pw:
        a = API(client)
        _, target = bind(a, wire, "model")
        origin = str(client.base_url).rstrip("/")
        assert urlsplit(origin).hostname == urlsplit(wire.url).hostname == "127.0.0.1"
        browser = pw.chromium.launch(executable_path=browser_exe)
        ctx = browser.new_context(service_workers="block", locale="zh-CN")
        denied = []

        def local_only(route):
            if route.request.url.startswith(origin + "/"):
                route.continue_()
            else:
                denied.append(True)
                route.abort()

        ctx.route("**/*", local_only)
        p = ctx.new_page()
        try:
            p.goto(origin + "/#projects")
            p.get_by_label("已有项目令牌", exact=True).fill(a.project["token"])
            p.get_by_role("button", name="重新授权", exact=True).click()
            p.get_by_text("旧版管理员绑定（兼容已有配置）", exact=True).click()
            expect(p.get_by_role("region", name="小夜灯真实产品")).to_be_visible()
            yield a, target, p
            assert not denied
        finally:
            ctx.close()
            browser.close()


def report_articles(p, rid, question):
    p.evaluate('(id) => { location.hash="report/"+id }', rid)
    details = (
        p.locator("section")
        .filter(has=p.get_by_role("heading", name="逐条评测结果", exact=True))
        .last.locator("details")
        .first
    )
    expect(details.locator("article b").first).to_contain_text(question)
    if not details.evaluate("e => e.open"):
        details.locator(":scope > summary").click()
    return details.locator("article")


def capture(node, name):
    if location := os.getenv("PRE002B_EVIDENCE_DIR"):
        path = Path(location)
        path.mkdir(parents=True, exist_ok=True)
        node.screenshot(path=str(path / (name + ".png")), animations="disabled")


def test_continuation_report_keeps_own_reply_score_trace_and_manifest(migrated, wire):
    with viewer(migrated, wire) as (a, target, p):
        prompts = ["离线页面核对第一轮", "离线页面核对续问"]
        standards = [
            metric(a, "behavior", "xy.llm.generate", state="completed"),
            metric(a, "exact", "不匹配的离线参考答案"),
        ]
        rows = []
        for n, (q, mid) in enumerate(zip(prompts, standards), 1):
            prev = {"previous_run_id": rows[-1]["run_id"]} if rows else {}
            rid = task(a, target, input=q, metric_version_ids=[mid], **prev)
            d = finished(a, rid)
            (c,) = d["cases"]
            (t,) = c["turns"]
            (s,) = t["scores"]
            ext = t["extensions"]["xiyue"]
            tr = t["trace"]
            assert d["snapshot"]["history"] == prompts[:n] and t["turn_id"] == n
            manifest = d["snapshot"]["target"]["xiyue"]["manifest"]
            assert manifest == wire.manifests["model"]
            assert (
                s["metric_version_id"] == mid
                and s["status"] == ("passed" if n == 1 else "failed")
                and s["score"] == (1 if n == 1 else 0)
            )
            assert (
                t["output"] == wire.results["model", ext["request_id"]]["output"]
                and t["output"]
            )
            assert (
                tr["id"]
                != tr["adapter_trace_id"]
                == wire.results["model", ext["request_id"]]["trace_id"]
            )
            span_ids = {x["span_id"] for x in tr["spans"]}
            assert span_ids
            with sqlite3.connect(migrated[1].as_uri() + "?mode=ro", uri=True) as db:
                data = db.execute(
                    "SELECT t.turn_id,t.output,m.status,m.score,v.id,v.adapter_trace_id,r.snapshot FROM runs r JOIN case_results c ON c.run_id=r.id JOIN turn_results t ON t.case_result_id=c.id JOIN metric_results m ON m.turn_result_id=t.id JOIN traces v ON v.turn_result_id=t.id WHERE r.project_id=? AND r.id=? AND t.id=? AND m.metric_version_id=?",
                    (a.project["id"], rid, t["id"], mid),
                ).fetchone()
                assert data[:6] == (
                    n,
                    t["output"],
                    s["status"],
                    s["score"],
                    tr["id"],
                    tr["adapter_trace_id"],
                )
                assert json.loads(data[6])["target"]["xiyue"]["manifest"] == manifest
                assert {
                    r[0]
                    for r in db.execute(
                        "SELECT span_id FROM spans WHERE trace_id=?", (tr["id"],)
                    )
                } == span_ids
            article = report_articles(p, rid, q)
            expect(article).to_have_count(1)
            expect(article.locator("b")).to_have_text(f"第 {n} 轮 · {q}")
            expect(
                article.get_by_text("实际：" + t["output"], exact=True)
            ).to_be_visible()
            expect(article.locator(".badge")).to_have_text(
                "通过 · 1" if n == 1 else "失败 · 0"
            )
            expect(article).to_contain_text(s["reason"])
            capture(article, f"model-report-turn{n}")
            p.get_by_text("本次小夜灯使用的版本", exact=True).click()
            expect(
                p.get_by_text(manifest["weights_sha256"], exact=True).first
            ).to_be_visible()
            article.get_by_role("button", name=f"查看第 {n} 轮链路", exact=True).click()
            expect(p).to_have_url(p.url.split("#")[0]+"#report/"+rid)
            detail=p.get_by_role("dialog",name="本轮调用链",exact=True)
            expect(detail).to_be_visible();detail.get_by_text("本轮输入与回复",exact=True).click()
            expect(detail.locator("pre").nth(0)).to_contain_text(q)
            expect(detail.locator("pre").nth(1)).to_contain_text(t["output"])
            detail.locator('.ux-span-row').filter(has_text='xy.llm.generate').click()
            expect(detail.get_by_role("heading",name="节点详情 · xy.llm.generate",exact=True)).to_be_visible()
            if n==2: capture(detail.locator('.ux-node'),'model-turn2-span')
            p.keyboard.press('Escape')
            rows.append(
                dict(
                    run_id=rid,
                    case_result_id=c["id"],
                    turn_result_id=t["id"],
                    turn_id=n,
                    input=q,
                    output=t["output"],
                    session_id=ext["session_id"],
                    generation=ext["generation"],
                    request_id=ext["request_id"],
                    platform_trace_id=tr["id"],
                    device_trace_id_fixture=tr["adapter_trace_id"],
                    spans=tr["spans"],
                    local_score=s,
                    fixture_manifest=manifest,
                    report_link_verified=True,
                    sqlite_readback_equal=True,
                )
            )
        assert (
            rows[0]["session_id"] == rows[1]["session_id"]
            and rows[0]["generation"] == rows[1]["generation"]
        )
        for k in (
            "request_id",
            "run_id",
            "turn_result_id",
            "platform_trace_id",
            "device_trace_id_fixture",
        ):
            assert rows[0][k] != rows[1][k]
        fail = a.post("/failures", {"result_id": rows[1]["case_result_id"]})
        p.evaluate('(id)=>{location.hash="failures/"+id}', fail["id"])
        frozen = p.locator("article").filter(has_text=prompts[1])
        expect(frozen.locator("b")).to_have_text("第 2 轮 · " + prompts[1])
        expect(frozen.locator(".badge")).to_have_text("失败 · 0")
        assert (
            a.do("POST", f"/tasks/{rows[-1]['run_id']}/end-conversation", {})
            == {"closed": True}
            and not wire.sessions
            and len(wire.posted) == 2
        )
        if location := os.getenv("PRE002B_EVIDENCE_DIR"):
            (Path(location) / "model-observed.json").write_text(
                json.dumps(
                    dict(
                        origin="offline_mTLS_fixture_only",
                        live_device=False,
                        external_judge=False,
                        rows=rows,
                    ),
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf8",
            )


def test_batch_gap_does_not_shift_answers_scores_or_links(migrated, wire):
    with viewer(migrated, wire) as (a, target, p):
        questions = ["离线缺口一", "离线缺口二", "离线缺口三"]
        refs = ["参考甲", "参考乙", "参考丙"]
        version = dataset(
            a,
            [
                {
                    "name": "仅用于渲染缺轮的合成用例",
                    "turns": questions,
                    "references": refs,
                }
            ],
        )
        mid = metric(a, "contains", "合成")
        rid = task(
            a, target, dataset_version_id=version["id"], metric_version_ids=[mid]
        )
        d = finished(a, rid)
        (c,) = d["cases"]
        assert [t["turn_id"] for t in c["turns"]] == [1, 2, 3]
        # Withhold the first and middle row from this browser response only. Do not mutate DB/history.
        third = c["turns"][2]
        c["turns"] = [third]
        p.route(
            "**/reports/tasks/" + rid,
            lambda route: route.fulfill(json={"data": d, "error": None}),
        )
        arts = report_articles(p, rid, questions[0])
        expect(arts).to_have_count(3)
        for i, (q, ref) in enumerate(zip(questions, refs)):
            art = arts.nth(i)
            expect(art.locator("b")).to_have_text(f"第 {i + 1} 轮 · {q}")
            expect(art.get_by_text("预期：" + ref, exact=True)).to_be_visible()
            expect(
                art.get_by_text(
                    "实际：" + (third["output"] if i == 2 else "无回复证据"), exact=True
                )
            ).to_be_visible()
            expect(art.get_by_role("button")).to_have_count(1 if i == 2 else 0)
            expect(art.locator(".badge")).to_have_count(1 if i == 2 else 0)
        arts.nth(2).get_by_role("button", name="查看第 3 轮链路").click()
        expect(p).to_have_url(p.url.split("#")[0]+"#report/"+rid)
        drawer=p.get_by_role('dialog',name='本轮调用链',exact=True);expect(drawer).to_be_visible()
        drawer.get_by_text('本轮输入与回复',exact=True).click()
        expect(drawer.locator('pre').nth(1)).to_contain_text(third['output'])
