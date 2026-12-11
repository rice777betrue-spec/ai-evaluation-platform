"""Bench native scrolling: short instructions are quiet, long instructions remain editable."""
import os

import pytest
from playwright.sync_api import expect, sync_playwright

from test_http import API, migrated, server


@pytest.mark.parametrize('width,height,touch', [(1360, 760, False), (390, 844, True)])
def test_instruction_and_configuration_scroll(migrated, width, height, touch):
    with server(*migrated) as c, sync_playwright() as pw:
        a = API(c)
        target = a.post('/targets', {'name': '文本模拟器', 'adapter': 'mock.llm'})['id']
        browser = pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'],
                                     ignore_default_args=['--hide-scrollbars'])
        p = browser.new_page(viewport={'width': width, 'height': height}, has_touch=touch)
        p.goto(str(c.base_url).rstrip('/') + '/#projects')
        p.get_by_label('已有项目令牌').fill(a.project['token'])
        p.get_by_role('button', name='重新授权', exact=True).click()
        expect(p.get_by_text('已授权', exact=True)).to_be_visible()
        p.goto(str(c.base_url).rstrip('/')+'/#bench')
        p.get_by_label('被测对象', exact=True).select_option(target)
        p.get_by_role('radio', name='回答并评分').check()
        panel = p.get_by_role('region', name='测试配置')
        summary = panel.locator('summary', has_text='高级配置')
        summary.focus(); summary.press('Enter')
        editor = panel.get_by_role('textbox', name='回答要求（选填）')
        expect(editor).to_be_visible()
        p.evaluate('document.fonts.ready.then(()=>true)')

        def heights():
            return editor.evaluate('e=>[e.clientHeight,e.scrollHeight]')

        columns = p.locator('.bench > section')
        def layout():
            return columns.evaluate_all('els=>els.map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y+scrollY,r.width].map(Math.round)})')

        initial = layout()
        short, scroll = heights()
        assert short == scroll
        editor.fill('简短回答。')
        assert heights() == [short, short]
        editor.fill('一\n二\n三\n四')
        medium, scroll = heights()
        assert medium == scroll and medium > short
        editor.fill('\n'.join(f'第 {n} 行' for n in range(80)))
        tall, scroll = heights()
        assert medium < tall < scroll
        assert tall <= editor.evaluate('e=>6*parseFloat(getComputedStyle(e).lineHeight)+parseFloat(getComputedStyle(e).paddingTop)+parseFloat(getComputedStyle(e).paddingBottom)+1')
        editor.press('Control+Home'); editor.press('Control+End')
        p.wait_for_function('e=>e.selectionEnd===e.value.length && e.scrollTop+e.clientHeight>=e.scrollHeight-parseFloat(getComputedStyle(e).lineHeight)', arg=editor.element_handle())
        assert layout() == initial
        editor.fill('')
        assert heights() == [short, short]

        # Native keyboard and wheel still scroll the containing panel to its end,
        # without moving an adjacent panel or introducing a horizontal scrollbar.
        assert panel.evaluate('e=>e.scrollHeight>e.clientHeight')
        summary.focus(); summary.press('Home')
        p.wait_for_function('e=>e.scrollTop<1', arg=panel.element_handle())
        if touch:
            summary.press('End')
        else:
            panel.get_by_role('heading', name='测试配置').hover()
            p.mouse.wheel(0, 2400)
        p.wait_for_function('e=>e.scrollTop+e.clientHeight>=e.scrollHeight-1', arg=panel.element_handle())
        assert columns.evaluate_all('els=>els.every(e=>e.scrollWidth<=e.clientWidth+1) && els.slice(1).every(e=>e.scrollTop===0)')
        assert p.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert layout() == initial

        scrollbar_button = "e=>getComputedStyle(e,'::-webkit-scrollbar-button').display"
        if touch:
            assert p.evaluate("matchMedia('(pointer:coarse)').matches")
            assert panel.evaluate(scrollbar_button) != 'none'
        else:
            assert panel.evaluate(scrollbar_button) == 'none'
            p.emulate_media(forced_colors='active')
            assert panel.evaluate(scrollbar_button) != 'none'
        browser.close()
