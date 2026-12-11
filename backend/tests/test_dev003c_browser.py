"""Real browser + loopback API + transient fixture, never persist the bearer."""

import os
from playwright.sync_api import expect, sync_playwright
from test_http import migrated as migrated
from test_http import ROOT, API, server
from test_dev003c_experiments import fixture_pair, until


def test_user_journey(migrated):
    from pathlib import Path
    shots = Path(os.getenv("AI_EVAL_C_SHOTS", ROOT / "artifacts/qa/c"))
    shots.mkdir(parents=True, exist_ok=True)
    with server(*migrated) as c, sync_playwright() as pw:
        a = API(c)
        fixture_pair(a)
        origin = str(c.base_url).rstrip("/")
        browser = pw.chromium.launch(executable_path=os.environ.get("AI_EVAL_BROWSER"))
        p = browser.new_page(locale="zh-CN", viewport={"width": 1440, "height": 1040})
        p.route(
            "**/*",
            lambda r: (
                r.continue_()
                if r.request.url.startswith(origin + "/")
                or r.request.url.startswith("blob:")
                else r.abort()
            ),
        )
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.goto(origin + "/#projects")
        b = lambda n: p.get_by_role("button", name=n, exact=True)
        f = lambda n: p.get_by_label(n, exact=True)

        def snap(n):
            p.evaluate("window.scrollTo(0,0)")
            p.screenshot(path=str(shots / (n + ".png")), animations="disabled")

        f("已有项目令牌").fill(a.project["token"])
        b("重新授权").click()
        expect(f("当前项目")).to_have_value(a.project["id"])
        b("版本对比").click()
        b("新建 A/B 实验").click()
        f("共同数据集").select_option(label="客服回归")
        f("共同数据版本").select_option(index=1)
        f("共同指标版本").select_option(index=1)
        for i in (0, 1):
            f("评测对象").nth(i).select_option(label="合成模型")
        f("推理参数 JSON（可留空）").nth(1).fill('{"temperature":1}')
        b("创建一对任务").click()
        expect(b("对比所选实验")).to_be_enabled()
        snap("01-experiments")
        until(lambda: all(t["lifecycle"] == "completed" for t in a.do("GET", "/tasks")))
        b("对比所选实验").click()
        p.locator("summary").filter(has_text="确认语").filter(has_text="不通过 → 通过").click()
        expect(
            p.locator("details[open]").get_by_text("实际：", exact=False).first
        ).to_be_visible()
        snap("02-comparison")
        b("切换基线").click()
        expect(p.locator("summary").filter(has_text="确认语").filter(has_text="通过 → 不通过")).to_be_visible()
        b("版本对比").click()
        p.get_by_role("row").filter(has_text="基线 A").get_by_role(
            "button", name="任务报告"
        ).click()
        p.locator("summary").filter(has_text="确认语").click()
        b("生成 AI 摘要").click()
        expect(p.get_by_text("不可用：", exact=False)).to_be_visible()
        snap("03-task-report")
        with p.expect_download() as dl:
            b("导出 Excel").click()
        assert dl.value.suggested_filename.endswith(".xlsx")
        b("保存失败案例").click();b("确认保存失败案例").click();expect(p.get_by_text("已保存到失败案例库",exact=True)).to_be_visible();b("失败案例").click();b("查看案例").click()
        f("推测原因").fill("原配置未转换输入大小写，需回归核验。")
        b("保存处理记录").click()
        f("回归数据集").select_option(label="客服回归")
        b("加入回归集新版本").click()
        f("回归推理参数 JSON").fill('{"temperature":1}')
        b("手动执行回归").click()
        expect(b("回归报告")).to_be_visible()
        until(lambda: all(t["lifecycle"] == "completed" for t in a.do("GET", "/tasks")))
        b("刷新回归结果").click()
        expect(p.get_by_text("已完成 · 通过", exact=False)).to_be_visible()
        f("处理状态").select_option("fixed")
        b("保存处理记录").click()
        expect(p.locator(".badge").filter(has_text="已修复").first).to_be_visible()
        snap("04-failure")
        assert not errors
        browser.close()

