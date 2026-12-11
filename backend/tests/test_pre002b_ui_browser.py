"""Self-service UI acceptance on a disposable localhost server. No product network."""

import os
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from test_http import migrated, server  # noqa: F401
from xiyue_fixture import wire, certs  # noqa: F401


def test_new_project_draft_connection_and_two_modes(migrated, wire, certs, tmp_path):
    env, path = migrated
    with server(env, path) as http, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ["AI_EVAL_BROWSER"])
        p = browser.new_page(viewport={"width": 1440, "height": 980}, locale="zh-CN")
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("dialog", lambda d: d.accept())
        b = lambda s: p.get_by_role("button", name=s, exact=True)
        f = lambda s: p.get_by_label(s, exact=True)
        p.goto(str(http.base_url).rstrip("/") + "/#projects")
        f("项目名称").fill("网页自助接入验收")
        b("创建项目").click()
        expect(p.get_by_text("已授权", exact=True)).to_be_visible()
        with p.expect_download() as dl:
            b("保存当前项目访问凭据").click()
        access = json.loads(Path(dl.value.path()).read_text("utf-8"))
        assert access["origin"] == str(http.base_url).rstrip("/")
        b("接入管理").click()
        b("添加评测对象").click()
        f("对象名称").fill("独立模型 · 仅离线合同")
        f("设备 API 服务地址").fill(wire.url)
        b("保存连接配置").click()
        expect(
            p.get_by_text("连接已保存。未发送任何设备请求。", exact=True)
        ).to_be_visible()
        expect(b("验证连接")).to_be_disabled()
        assert not wire.calls
        b("进入模型评测").click()
        expect(p.get_by_role("heading", level=1)).to_have_text("模型评测")
        expect(f("被测对象").locator("option:checked")).to_have_text(
            "独立模型 · 仅离线合同"
        )
        expect(b("发送评测")).to_be_disabled()
        expect(b("检查接入配置与授权")).to_be_visible()
        b("业务评测").click()
        expect(p.get_by_text("还没有被测对象。", exact=True)).to_be_visible()
        b("接入管理").click()
        p.get_by_text("认证凭据管理 · mTLS", exact=True).click()
        f("凭据名称").fill("仅合同测试客户端")
        f("服务端 CA（PEM）").set_input_files(certs / "ca.pem")
        f("客户端证书（PEM）").set_input_files(certs / "model.pem")
        f("客户端私钥（PEM，不回显）").set_input_files(certs / "model.key")
        b("导入认证凭据").click()
        expect(
            p.get_by_text("凭据已加密保存。私钥不返回浏览器。", exact=True)
        ).to_be_visible()
        b("编辑连接").click()
        f("认证凭据").select_option(label="仅合同测试客户端")
        b("保存连接配置").click()
        expect(
            p.get_by_text(
                "没有生效的设备授权窗口。可编辑配置、查看历史；请先申请测试窗口。",
                exact=False,
            )
        ).to_be_visible()
        assert not wire.calls and not errors
        for width in (1440, 1049, 390):
            p.set_viewport_size({"width": width, "height": 980})
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
        browser.close()
