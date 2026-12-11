"""The reference layout uses actual turn and span data, not prototype placeholders."""
import os
from playwright.sync_api import expect, sync_playwright
from test_http import API, migrated, server


def test_workbench_displays_actual_answer_and_steps(migrated):
    with server(*migrated) as c, sync_playwright() as pw:
        a = API(c)
        target = a.post('/targets', dict(name='业务模拟器', adapter='mock.business'))['id']
        browser = pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        p = browser.new_page(locale='zh-CN', viewport=dict(width=1440, height=920))
        p.goto(str(c.base_url).rstrip('/') + '/#projects')
        button = lambda n: p.get_by_role('button', name=n, exact=True)
        p.get_by_label('已有项目令牌').fill(a.project['token']); button('重新授权').click()
        expect(p.get_by_text('已授权', exact=True)).to_be_visible(); p.goto(str(c.base_url).rstrip('/')+'/#bench')
        p.get_by_label('被测对象', exact=True).select_option(target)
        expect(p.get_by_role('radio', name='只看回答')).to_be_checked()
        expect(p.locator('.bench-rules')).to_have_count(0)
        p.get_by_label('测试输入').fill('remember 示例'); button('发送评测').click()
        expect(button('查看本轮链路')).to_be_visible(); row, = a.do('GET','/trace-search')
        detail = a.do('GET', '/trace-turns/' + row['id'])
        expect(p.locator('.bench-output')).to_have_text(detail['output'])
        assert not detail['scores'] and detail['spans']
        assert detail['assessment'] == 'not_applicable'
        expect(p.get_by_text('不适用', exact=True)).to_be_visible()
        toggle = p.locator('summary').filter(has_text=f"运行步骤（{len(detail['spans'])}）")
        toggle.focus(); toggle.press('Enter')
        steps = p.locator('.bench-steps li'); expect(steps).to_have_count(len(detail['spans']))
        for item, span in zip(steps.all(), detail['spans']):
            expect(item).to_contain_text(span['name']); duration = span['duration_ms']
            text = p.evaluate("v=>v==null?'未采集':v>0&&v<.1?(v*1000).toFixed(1)+' μs':v.toFixed(2)+' ms'", duration)
            expect(item.get_by_text(text, exact=True)).to_be_visible()
        button('新对话').click(); expect(p.locator('.bench-output')).to_have_text(detail['output']);expect(p.get_by_label('测试输入')).to_have_value('')
        assert len(a.do('GET','/trace-search')) == 1
        browser.close()
