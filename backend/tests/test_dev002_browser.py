"""Real Chromium, real same-origin HTTP, disposable migrated DB; synthetic input only."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from test_http import ROOT, API, migrated, server


def test_web_journey(migrated):
    shots = Path(os.getenv('AI_EVAL_SCREENSHOTS', ROOT / 'artifacts/qa/a'))
    shots.mkdir(exist_ok=True, parents=True)
    with server(*migrated) as c, sync_playwright() as pw:
        base = str(c.base_url).rstrip('/')
        browser = pw.chromium.launch(executable_path=os.getenv('AI_EVAL_BROWSER') or None)
        page = browser.new_page(viewport={'width': 1536, 'height': 960},locale='zh-CN')
        page.route('**/*', lambda r: r.continue_() if r.request.url.startswith(base+'/') else r.abort())
        errors=[]; page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('dialog', lambda d: d.accept())
        btn=lambda name: page.get_by_role('button', name=name, exact=True)
        field=lambda name: page.get_by_label(name, exact=True)
        def snap(name): page.screenshot(path=str(shots/(name+'.png')),animations='disabled')
        page.goto(base+'/#projects'); field('项目名称').fill('合成对话验收')
        with page.expect_response(lambda r:r.url.endswith('/api/v1/projects') and r.request.method=='POST') as created: btn('创建项目').click()
        api=API(c,created.value.json()['data']); field('对象名称').fill('本机文本模拟器'); btn('注册对象').click()
        expect(page.get_by_text('已注册模拟对象')).to_be_visible(); snap('05-projects')
        assert api.do('GET','/datasets')==[]
        btn('模型评测').click();page.get_by_role('radio',name='多轮',exact=True).check(); field('被测对象').select_option(label='本机文本模拟器')
        for inp, prev in [('第一问','(none)'),('第二问','第一问')]:
            field('测试输入').fill(inp); btn('发送评测').click(); expect(page.get_by_text(f'previous={prev}',exact=False)).to_be_visible()
        ds=api.post('/datasets',{'name':'合成场景集'})['id']; count=len(api.do('GET','/tasks'))
        page.get_by_role('radio',name='回答并评分').check();page.get_by_text('新建文本包含指标',exact=True).click(); field('应包含文本').fill('previous='); btn('创建指标').click(); btn('补充评分').click()
        expect(page.get_by_text('已按已有回复评分，未重新执行')).to_be_visible(); assert len(api.do('GET','/tasks'))==count
        btn('保存本轮用例').click();field('保存至数据集').select_option(ds); field('用例名称').fill('连续两轮问答'); btn('保存为用例').click(); expect(page.get_by_text('已保存为新数据集版本')).to_be_visible(); snap('02-bench');page.keyboard.press('Escape')
        page.get_by_text('新建 AI 裁判指标',exact=True).click(); field('评分标准').fill('回答与问题相关'); btn('创建 AI 指标').click(); btn('补充评分').click()
        expect(page.get_by_text('未配置已授权的本机裁判模型',exact=False)).to_be_visible(); snap('02-hybrid-unscored')
        assert len(api.do('GET','/tasks'))==count
        btn('测试数据集').click(); btn('合成场景集').click(); field('已发布版本').select_option(label='版本 1'); expect(page.get_by_text('连续两轮问答')).to_be_visible()
        btn('编辑新版本').click(); field('用例 1 名称').fill('双轮上下文'); btn('发布版本').click(); expect(page.get_by_text('双轮上下文')).to_be_visible(); snap('03-datasets')
        items=[{'name':f'文本样例 {i:02}', 'turns':[f'合成输入 {i:02}']} for i in range(1,21)]
        v=api.post(f'/datasets/{ds}/versions',{'cases':items,'base_number':2}); assert len(api.do('GET',f'/datasets/{ds}/versions'))==3
        btn('批量评测').click(); btn('新建任务').click(); field('任务目标').select_option(label='本机文本模拟器');btn('下一步').click();field('任务数据集').select_option(ds);field('数据集版本').select_option(v['id']);btn('下一步').click();field('评分指标').select_option(label='previous= · v1');btn('下一步').click();btn('提交批量评测').click()
        expect(page.get_by_text('已执行 20 / 20',exact=False)).to_be_visible(timeout=30000); expect(page.locator('section').filter(has=page.get_by_role('heading',name='任务详情')).get_by_text('已完成',exact=True)).to_be_visible(timeout=30000); rid=page.url.rsplit('/',1)[1]; p=api.do('GET',f'/tasks/{rid}/progress'); assert (p['lifecycle'],p['passed'],p['coverage'])==('completed',20,1);snap('04-tasks')
        btn('总览').click(); expect(page.get_by_text('100.0%',exact=True).first).to_be_visible(); snap('01-overview'); assert not errors
        page.reload(); expect(field('当前项目')).to_have_value(api.project['id']);btn('项目管理').click()
        expect(page.get_by_text('已授权',exact=True)).to_be_visible(); btn('总览').click()
        expect(page.get_by_text('100.0%',exact=True).first).to_be_visible()
        print('Chromium: 5 live pages, 2 conversational turns, rescore without dispatch, immutable versions, 20/20 synthetic batch passed')
        browser.close()
