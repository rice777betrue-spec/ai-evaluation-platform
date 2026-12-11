"""Browser smoke against disposable loopback fixtures, never 8112 or a real lamp."""

import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from test_http import migrated as migrated, server
from resident_fixture import resident_wire as resident_wire, certs as certs


def test_web_connect_free_question_and_audio_report(migrated, resident_wire, certs):
    env, path = migrated
    out = Path(os.environ["AI_EVAL_RESIDENT_SHOTS"])
    out.mkdir(parents=True, exist_ok=True)
    with server(env, path) as http, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ["AI_EVAL_BROWSER"])
        page = browser.new_page(
            viewport={"width": 1440, "height": 1000}, locale="zh-CN"
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        b = lambda text: page.get_by_role("button", name=text, exact=True)
        f = lambda text: page.get_by_label(text, exact=True)
        page.goto(str(http.base_url).rstrip("/") + "/#projects")
        f("项目名称").fill("常驻接入网页离线合同测试（非真机）")
        b("创建项目").click()
        expect(page.get_by_text("已授权", exact=True)).to_be_visible()
        b("接入管理").click()
        page.get_by_text("认证凭据管理 · mTLS", exact=True).click()
        f("凭据名称").fill("仅离线临时凭据")
        for label, file in [
            ("服务端 CA（PEM）", "ca.pem"),
            ("客户端证书（PEM）", "business.pem"),
            ("客户端私钥（PEM，不回显）", "business.key"),
        ]:
            f(label).set_input_files(certs / file)
        b("导入认证凭据").click()
        expect(
            page.get_by_text("凭据已加密保存。私钥不返回浏览器。", exact=True)
        ).to_be_visible()
        b("添加评测对象").click()
        f("对象名称").fill("业务评测 · 离线合同假件")
        f("接入适配器").select_option("xiyue.business")
        f("设备 API 服务地址").fill(resident_wire.url)
        f("认证凭据").select_option(label="仅离线临时凭据")
        b("保存连接配置").click()
        expect(b("验证连接")).to_be_enabled()
        assert not resident_wire.calls
        expect(
            page.get_by_text("常驻服务 · 不需测试窗口或预登记问题", exact=True)
        ).to_be_visible()
        expect(b("测试窗口与授权")).to_have_count(0)
        b("验证连接").click()
        expect(
            page.get_by_text("已完成主动连接验证；没有发送测试问题", exact=True)
        ).to_be_visible()
        assert all(method == "GET" for _, method, _ in resident_wire.calls)
        page.screenshot(path=str(out / "01-离线网页连接.png"), full_page=True)
        b("进入业务评测").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("业务评测")
        f("测试输入").fill("这是自由输入的网页测试，不是预登记问题。")
        b("发送评测").click()
        expect(page.get_by_text("软件播放流程已完成", exact=True)).to_be_visible(
            timeout=20000
        )
        expect(
            page.get_by_text("未验证；播放程序回执不代表已被人听见", exact=True)
        ).to_be_visible()
        page.screenshot(path=str(out / "02-离线业务语音证据.png"), full_page=True)
        assert len(resident_wire.posted) == 1
        b("查看本轮链路").click()
        expect(page.get_by_role('dialog',name='本轮调用链',exact=True)).to_be_visible()
        expect(page.get_by_role('heading', level=1)).to_have_text('业务评测')
        page.screenshot(path=str(out / "03-离线调用链.png"), full_page=True)
        assert not errors
        browser.close()
