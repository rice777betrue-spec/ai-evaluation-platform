"""Render filters and varied real mock requests at three container sizes (not snapshot CSS tests)."""
import os
from playwright.sync_api import expect, sync_playwright
from test_http import API, migrated, server
from test_dev002_queue import until


def test_trace_controls_and_result_columns(migrated):
    with server(*migrated) as c, sync_playwright() as pw:
        a = API(c)
        target = a.post('/targets', {'name': '合成文本目标', 'adapter': 'mock.llm'})['id']
        for text in ('短', '长问题' * 80):
            task = a.do('POST', '/tasks', {'target_id': target, 'input': text, 'client_key': text[:8]}, 202)
            until(lambda: a.do('GET', '/tasks/' + task['id'] + '/progress')['lifecycle'] == 'completed')
        browser = pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        p = browser.new_page(locale='zh-CN', viewport={'width': 1440, 'height': 920})
        p.goto(str(c.base_url).rstrip('/') + '/#projects')
        b = lambda n: p.get_by_role('button', name=n, exact=True)
        p.get_by_label('已有项目令牌').fill(a.project['token']); b('重新授权').click()
        expect(p.get_by_text('已授权', exact=True)).to_be_visible(); b('运行记录').click()
        rows = p.locator('.trace-table tbody tr'); expect(rows).to_have_count(2)
        p.evaluate('document.fonts.ready.then(()=>true)')
        for width in (1440, 1049, 390):
            p.set_viewport_size({'width': width, 'height': 920})
            boxes = p.locator('.trace-filters :is(input,select)').evaluate_all(
                'els=>els.map(e=>{const {x,y,height}=e.getBoundingClientRect();return [x,y,height]})')
            assert len(boxes) == 5 and max(b[2] for b in boxes) - min(b[2] for b in boxes) <= 1
            if width == 1440:
                assert max(b[1] for b in boxes) - min(b[1] for b in boxes) <= 1
            if width == 390:
                assert max(b[0] for b in boxes) - min(b[0] for b in boxes) <= 1
            if width >= 1049:
                columns = p.locator('.trace-table tr').evaluate_all(
                    'rs=>rs.map(r=>Array.from(r.cells,c=>c.getBoundingClientRect().left))')
                assert len(columns[0]) == 6 and all(abs(x-y) <= 1 for row in columns[1:] for x,y in zip(columns[0],row))
            assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
            print('Trace control boxes (x, y, height) at', width, boxes)
        p.get_by_label('搜索追踪').fill('短'); expect(rows).to_have_count(1)
        p.get_by_label('追踪状态').select_option('failed'); expect(p.get_by_text('无匹配记录')).to_be_visible()
        p.get_by_label('追踪状态').select_option('succeeded'); expect(rows).to_have_count(1)
        b('查看链路').click(); expect(p.get_by_role('heading', name='请求详情 · 模拟数据 · mock')).to_be_visible()
        p.get_by_label('追踪日期 UTC').fill('2000-01-01'); expect(p.get_by_text('无匹配记录')).to_be_visible()
        p.get_by_label('追踪日期 UTC').fill(''); expect(rows).to_have_count(1)
        browser.close()
