import os
from playwright.sync_api import expect, sync_playwright
from test_http import API, ROOT, migrated, server


def test_only_demo_tools_are_green(migrated):
    with server(*migrated) as client, sync_playwright() as pw:
        user = API(client)
        user.post('/targets', {'name': '用于外观验收的模拟器', 'adapter': 'mock.business'})
        browser = pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        page = browser.new_page(viewport={'width': 1230, 'height': 960})
        page.goto(str(client.base_url).rstrip('/') + '/#projects')
        section = lambda name: page.get_by_role('region', name=name, exact=True)
        button = lambda name: page.get_by_role('button', name=name, exact=True)
        bg = lambda el: el.evaluate('e => getComputedStyle(e).backgroundColor')
        green = 'rgb(241, 248, 243)'
        demos = section('演示项目体验')
        expect(demos.get_by_text('仅测试')).to_be_visible()
        assert bg(demos) == green and bg(page.locator('section').filter(has=button('创建项目'))) != green
        for entry in ['创建合成演示项目','体验 A/B 对比与回归']:
            expect(demos.get_by_role('button',name=entry)).to_be_visible()
        page.get_by_label('已有项目令牌').fill(user.project['token']); button('重新授权').click()
        mock = section('模拟被测对象'); expect(mock.get_by_text('仅测试')).to_be_visible(); assert bg(mock) == green
        mock.get_by_role('button',name='检查能力与连接').click(); expect(mock.locator('pre')).to_contain_text('healthy')
        shots=ROOT/'artifacts/qa/simulation-panels'; shots.mkdir(parents=True,exist_ok=True); mock.screenshot(path=str(shots/'mock-target.png'))
        button('总览').click(); expect(section('模拟对象连接状态')).to_have_count(0);expect(page.get_by_label('统计来源')).to_be_visible()
        for nav in ['模型评测','业务评测','批量评测','版本对比','测试数据集','评分标准','运行记录','评测报告','失败案例','模型配置']:
            button(nav).click(); expect(page.get_by_role('heading',name=nav,exact=True,level=1)).to_be_visible();expect(page.locator('.simulation-panel')).to_have_count(0)
        button('业务评测').click();page.get_by_label('被测对象',exact=True).select_option(label='用于外观验收的模拟器');expect(page.get_by_text('模拟数据 · mock',exact=False)).to_be_visible();browser.close()
