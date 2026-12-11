"""Real Chromium navigation/reload and responsive controls on disposable projects."""
import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
from test_http import migrated, server  # noqa: F401


def test_remember_across_navigation_reload_and_new_tab(migrated):
    with server(*migrated) as c, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ["AI_EVAL_BROWSER"])
        context = browser.new_context(viewport={"width": 1440, "height": 960}, locale="zh-CN")
        page = context.new_page(); errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('dialog', lambda d: d.accept())
        origin = str(c.base_url).rstrip('/')
        page.goto(origin + '/#projects')
        def button(name): return page.get_by_role('button', name=name, exact=True)
        def create(name):
            page.get_by_label('项目名称', exact=True).fill(name);button('创建项目').click()
            expect(page.get_by_label('当前项目').locator('option:checked')).to_have_text(name)
        create('记忆项目甲')
        with page.expect_download() as dl: button('保存当前项目访问凭据').click()
        access = json.loads(Path(dl.value.path()).read_text('utf-8'))
        for route in ['model-eval','business-eval','metrics','projects']:
            page.goto(origin + '/#' + route)
            expect(page.get_by_label('当前项目').locator('option:checked')).to_have_text('记忆项目甲')
            page.reload()
            expect(page.get_by_label('当前项目').locator('option:checked')).to_have_text('记忆项目甲')
        create('记忆项目乙')
        page.get_by_label('当前项目').select_option(label='记忆项目甲')
        expect(page.get_by_text('当前项目', exact=True)).to_have_count(1)
        expect(page.get_by_label('当前项目')).to_be_enabled()
        page.reload()
        expect(page.get_by_label('当前项目').locator('option:checked')).to_have_text('记忆项目甲')
        other = context.new_page();other.goto(origin + '/#business-eval')
        expect(other.get_by_label('当前项目').locator('option:checked')).to_have_text('记忆项目甲')
        # Browser storage and restore responses have no raw project credential.
        assert access['token'] not in page.evaluate('JSON.stringify([localStorage,sessionStorage,document.cookie])')
        cookies = context.cookies();assert any(x['httpOnly'] and x['sameSite']=='Strict' for x in cookies)
        button('忘记此项目授权').click()
        expect(page.get_by_label('当前项目').locator('option:checked')).to_have_text('记忆项目乙')
        page.reload();expect(page.get_by_label('当前项目').locator('option:checked')).to_have_text('记忆项目乙')
        assert not errors
        browser.close()


def test_light_borders_alignment_and_keyboard_focus(migrated):
    with server(*migrated) as c, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        page = browser.new_page(viewport={'width':1440,'height':960})
        origin = str(c.base_url).rstrip('/')
        page.goto(origin+'/#projects');page.get_by_label('项目名称',exact=True).fill('布局测试')
        page.get_by_role('button',name='创建项目',exact=True).click()
        expect(page.get_by_label('当前项目').locator('option:checked')).to_have_text('布局测试')
        page.get_by_role('button',name='业务评测',exact=True).click()
        for width in (1440,1049,900,640,390):
            page.set_viewport_size({'width':width,'height':960})
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
            headings=page.locator('.bench-panel-heading').evaluate_all('(els)=>els.map(e=>e.getBoundingClientRect().y)')
            if width>900: assert max(headings)-min(headings)<1
            options=page.locator('.bench-options fieldset').evaluate_all('(els)=>els.map(e=>e.getBoundingClientRect().toJSON())')
            if width>=1049: assert abs(options[0]['y']-options[1]['y'])<1
            buttons=page.locator('.bench-commands .btn').evaluate_all('(els)=>els.map(e=>({height:e.getBoundingClientRect().height,outline:getComputedStyle(e).outlineStyle,border:getComputedStyle(e).borderColor}))')
            assert max(x['height'] for x in buttons)-min(x['height'] for x in buttons)<1
            assert abs(options[0]['height']-buttons[0]['height'])<1
            assert all(x['outline']=='none' for x in buttons)
            assert buttons[0]['border']=='rgb(222, 222, 222)'
        page.set_viewport_size({'width':1440,'height':960})
        control=page.get_by_role('button',name='数据集评测',exact=True)
        control.focus();page.keyboard.press('Tab');page.keyboard.press('Shift+Tab');expect(control).to_be_focused()
        assert control.evaluate('e=>getComputedStyle(e).outlineStyle')=='solid'
        assert control.evaluate('e=>parseFloat(getComputedStyle(e).outlineWidth)')>=1
        browser.close()
