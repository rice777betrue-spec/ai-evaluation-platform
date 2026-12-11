import os
from playwright.sync_api import expect, sync_playwright
from test_http import migrated, server


def test_guided_navigation_and_separate_results(migrated):
    with server(*migrated) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        page = browser.new_page(viewport={'width': 1049, 'height': 1253})
        page.goto(str(client.base_url).rstrip('/') + '/#overview')
        button = lambda name: page.get_by_role('button', name=name, exact=True)
        field = lambda name: page.get_by_label(name, exact=True)
        expect(page.locator('.brand')).to_have_text('评测中台')
        expect(page.locator('nav button')).to_have_text(['总览','模型评测','业务评测','批量评测','版本对比','测试数据集','评分标准','Prompt 管理','运行记录','评测报告','失败案例','项目管理','接入管理','模型配置'])
        button('前往项目管理').click(); field('项目名称').fill('布局走查'); button('创建项目').click()
        expect(page.get_by_text('已授权', exact=True)).to_be_visible()
        button('总览').click(); button('选择评测对象').click(); expect(page.get_by_role('heading',name='接入管理',level=1)).to_be_visible();button('项目管理').click(); field('对象名称').fill('练习对象'); button('注册对象').click(); button('用此对象评测').click()
        expect(field('被测对象').locator('option:checked')).to_have_text('练习对象')
        page.get_by_role('radio',name='回答并评分').check(); page.get_by_text('新建文本包含指标', exact=True).click();field('应包含文本').fill('hello');button('创建指标').click()
        field('测试输入').fill('hello');button('发送评测').click();expect(page.get_by_text('分数 1 / 1',exact=True)).to_be_visible()
        button('评测报告').click();button('查看报告').click();expect(button('评测报告')).to_have_attribute('aria-current','page');button('返回报告列表').click()
        button('失败案例').click();expect(page.get_by_text('尚无已归档的失败证据')).to_be_visible();expect(field('查找任务报告')).to_have_count(0)
        page.go_back();expect(field('查找任务报告')).to_be_visible();browser.close()
