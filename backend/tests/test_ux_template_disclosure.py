"""Keyboard and visible semantics of the real template chooser and disclosure control."""
import os
from playwright.sync_api import expect, sync_playwright
from test_http import API, migrated, server


def test_template_is_optional_and_only_prefills(migrated):
    with server(*migrated) as c, sync_playwright() as pw:
        a = API(c)
        browser = pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        p = browser.new_page(locale='zh-CN', reduced_motion='reduce')
        p.goto(str(c.base_url).rstrip('/') + '/#projects')
        p.get_by_label('已有项目令牌').fill(a.project['token'])
        p.get_by_role('button', name='重新授权', exact=True).click()
        expect(p.get_by_text('已授权', exact=True)).to_be_visible()
        p.get_by_role('button', name='评分标准', exact=True).click()
        box = p.locator('.metric-templates'); summary = box.locator('summary')
        template = box.get_by_role('button', name='包含文本', exact=True)
        expect(summary).to_be_visible(); expect(template).to_be_hidden()
        p.get_by_label('搜索指标').fill('包含'); summary.focus(); summary.press('Space')
        expect(template).to_be_visible(); expect(box.get_by_role('button', name='正则匹配')).to_be_hidden()
        glyph = """s=>{const after=getComputedStyle(s,'::after');return [getComputedStyle(s).listStyleType,
           getComputedStyle(s,'::before').content,after.maskImage!=='none',after.right,after.transitionDuration]}"""
        assert summary.evaluate(glyph) == ['none','none',True,'3px','0s']
        p.emulate_media(forced_colors='active',reduced_motion='reduce')
        assert summary.evaluate(glyph)[:3] == ['none','none',True]
        assert summary.evaluate("s=>getComputedStyle(s,'::after').backgroundColor !== 'rgba(0, 0, 0, 0)'")
        p.emulate_media(forced_colors='none',reduced_motion='reduce')
        summary.press('Enter'); expect(template).to_be_hidden()
        summary.press('Enter'); template.focus(); template.press('Enter')
        expect(p.get_by_label('指标名称', exact=True)).to_have_value('包含文本')
        expect(p.get_by_label('指标名称', exact=True)).to_be_focused(); expect(template).to_be_hidden()
        assert not a.do('GET', '/metric-library')['project']
        browser.close()
