"""Disposable browser/API and local mTLS fixture only; no running user instance."""

import os

import pytest
from playwright.sync_api import expect, sync_playwright
from test_dev004b_integration import environment
from test_http import API, server
from test_http import migrated as migrated  # noqa: PLC0414 -- pytest fixture
from xiyue_fixture import certs as certs  # noqa: PLC0414 -- pytest fixture
from xiyue_fixture import wire as wire  # noqa: PLC0414 -- pytest fixture


def test_scoped_target_picker_to_report(migrated, wire):
    executable = os.getenv("AI_EVAL_BROWSER")
    if not executable:
        pytest.skip("Set AI_EVAL_BROWSER to an installed Chromium")
    with server(*environment(migrated, wire)) as c, sync_playwright() as pw:
        a = API(c)
        row = wire.bind(a.project["id"], "model")
        origin = str(c.base_url).rstrip("/")
        outbound = []
        browser = pw.chromium.launch(executable_path=executable, headless=True)
        page = browser.new_page()

        def local_only(r):
            if r.request.url.startswith(origin + "/"):
                r.continue_()
            else:
                outbound.append(r.request.url)
                r.abort()

        page.route("**/*", local_only)
        page.goto(origin + "/#projects")
        page.get_by_label("已有项目令牌", exact=True).fill(a.project["token"])
        page.get_by_role("button", name="重新授权", exact=True).click()
        page.get_by_text("旧版管理员绑定（兼容已有配置）", exact=True).click()
        panel = page.get_by_role("region", name="小夜灯真实产品")
        expect(panel).to_be_visible()
        mocks = page.get_by_role("region", name="模拟被测对象")
        expect(mocks.get_by_role("combobox").locator("option")).to_have_text(
            ["mock.llm", "mock.business", "mock.agent"]
        )
        panel.get_by_role("button", name="验证并接入", exact=True).click()
        expect(panel.get_by_text(row["name"], exact=True)).to_be_visible()
        panel.get_by_role("button", name="检查连接与版本").click()
        expect(
            panel.get_by_role("status").filter(
                has_text=wire.manifests["model"]["manifest_id"]
            )
        ).to_be_visible()
        assert all(m == "GET" for _, m, _ in wire.calls)
        panel.get_by_role("button", name="用此对象评测").click()
        expect(
            page.get_by_label("被测对象", exact=True).locator("option:checked")
        ).to_have_text(row["name"])
        page.get_by_label("测试输入", exact=True).fill("离线界面合同回合")
        page.get_by_role("button", name="发送评测", exact=True).click()
        expect(page.locator(".bench-output")).to_have_text(
            "这是一条合成回复。", timeout=15000
        )
        page.get_by_role("button", name="新对话", exact=True).click()
        # Results are retained now; their presence is no longer a cleanup barrier.
        # Wait for the UI's confirmed boundary, then check the original device ledger.
        expect(page.get_by_text("已开始新对话；先前结果仍可查看", exact=True)).to_be_visible()
        expect(page.locator(".bench-output")).to_have_count(1)
        assert not wire.sessions and len(wire.posted) == 1
        rid = wire.posted[0]["run_id"]
        page.evaluate('(id)=>{location.hash="report/"+id}', rid)
        page.get_by_text("本次小夜灯使用的版本", exact=True).click()
        expect(
            page.get_by_text(
                wire.manifests["model"]["weights_sha256"], exact=True
            ).first
        ).to_be_visible()
        assert not outbound
        browser.close()
