"""Real Chromium + disposable platform HTTP. All product data explicitly synthetic."""
import os,json,time
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from test_http import migrated,server,API
from test_dev003c_experiments import fixture_pair,ready


def test_six_workpackages_in_browser(migrated):
    out=Path(os.environ['UX002_SHOTS']);out.mkdir(parents=True,exist_ok=True)
    with server(*migrated) as http,sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        page=browser.new_page(viewport={'width':1440,'height':1000},locale='zh-CN')
        origin=str(http.base_url).rstrip('/'); errors=[]
        page.route('**/*',lambda route:route.continue_() if route.request.url.startswith(origin+'/') else route.abort())
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('dialog',lambda d:d.accept())
        b=lambda n:page.get_by_role('button',name=n,exact=True)
        f=lambda n:page.get_by_label(n,exact=True)
        page.goto(origin+'/#projects');f('项目名称').fill('UX-002 隔离验收 · 模拟数据')
        with page.expect_response(lambda r:r.url.endswith('/api/v1/projects') and r.request.method=='POST') as response:b('创建项目').click()
        project=response.value.json()['data'];a=API(http,project)
        t=a.post('/targets',dict(name='离线模拟模型',adapter='mock.llm'))
        m=a.post('/metrics',dict(name='包含 alpha',rule=dict(kind='contains',value='alpha')))
        b('模型评测').click(); f('被测对象').select_option(t['id']);page.get_by_role('radio',name='回答并评分',exact=True).check();f('规则评分标准').select_option(m['id'])
        f('测试输入').fill('alpha one');b('发送评测').click();expect(page.locator('.bench-output')).to_contain_text('alpha one')
        f('测试输入').fill('alpha two');expect(b('发送评测')).to_be_enabled();b('发送评测').click();expect(page.locator('.bench-output').last).to_contain_text('alpha two')
        page.get_by_text('历史评测结果（1）',exact=True).click();expect(page.locator('.bench-output')).to_have_count(2)
        page.screenshot(path=str(out/'01-连续独立单轮.png'),full_page=True)
        b('查看调用链').last.click();dialog=page.get_by_role('dialog',name='本轮调用链',exact=True);expect(dialog).to_be_visible();expect(page).to_have_url(origin+'/#model-eval');expect(dialog.get_by_text('Waterfall · 实测时间轴',exact=True)).to_be_visible()
        page.screenshot(path=str(out/'02-本轮调用链抽屉.png'),full_page=True);page.keyboard.press('Escape');expect(dialog).to_have_count(0)
        b('评分详情').last.click();expect(page.get_by_role('dialog',name='本轮评分详情')).to_be_visible();page.keyboard.press('Escape')
        page.get_by_role('radio',name='多轮',exact=True).check();f('测试输入').fill('alpha context');b('发送评测').click();expect(page.locator('.bench-output').last).to_contain_text('alpha context')
        f('测试输入').fill('alpha follow');b('发送评测').click();expect(page.locator('.bench-output').last).to_contain_text('alpha follow')
        assert 'alpha context' in page.locator('.bench-output').last.inner_text()
        b('标记问题').last.click();f('问题或失败原因').fill('人工标记：需要更自然的多轮回复');b('确认保存失败案例').click()
        expect(page.get_by_text('已保存到失败案例库',exact=True)).to_be_visible()
        b('测试数据集').click();b('导入数据集').click();imp=page.get_by_role('dialog',name='导入数据集',exact=True)
        data={'name':'bad.jsonl','mimeType':'application/json','buffer':b'{"question":"a"}\nnot json'}
        f('导入数据集文件').set_input_files(data);expect(imp.get_by_text('第 2 行 JSON 无效',exact=True)).to_be_visible()
        raw='名称,问题,参考答案,能力类别,入口类型\n单轮一,alpha,,模型能力,model\n重复,alpha,,模型能力,model\n单轮二,beta,,模型能力,model\n'
        # Exercise a real DOM drag/drop instead of only the file chooser.
        transfer=page.evaluate_handle("raw=>{const d=new DataTransfer();d.items.add(new File([raw],'验收.csv',{type:'text/csv'}));return d}",raw)
        page.locator('.ux-dropzone').dispatch_event('drop',{'dataTransfer':transfer})
        expect(imp.get_by_text('数据预览 · 3 条有效 / 0 条错误',exact=True)).to_be_visible();expect(imp.get_by_text('文件内重复 1 条（按完整问题序列识别）。',exact=True)).to_be_visible()
        page.screenshot(path=str(out/'03-导入映射与重复预览.png'),full_page=True);b('确认导入并发布新版本').click();expect(imp).to_have_count(0)
        expect(f('已发布版本').locator('option:checked')).to_have_text('版本 1')
        ds=next(d for d in a.do('GET','/datasets') if d['name']=='验收')
        b('导入数据集').click();f('导入数据集文件').set_input_files({'name':'多轮.jsonl','mimeType':'application/json','buffer':json.dumps({'name':'追问','turns':['alpha','beta'],'references':[None,'expected'],'category':'多轮对话','spec':{'entry':'model'}}).encode()})
        expect(b('确认导入并发布新版本')).to_be_enabled();f('导入方式').select_option('append');f('目标数据集').select_option(ds['id']);b('确认导入并发布新版本').click();expect(f('已发布版本').locator('option:checked')).to_have_text('版本 2')
        page.screenshot(path=str(out/'04-数据集列表与不可变版本.png'),full_page=True)
        b('模型评测').click();expect(page.locator('.bench-output').last).to_contain_text('alpha follow')
        b('保存用例').last.click();f('保存至数据集').select_option(ds['id']);f('用例名称').fill('网页保存的多轮');b('保存为用例').click();expect(page.get_by_text('已保存为新数据集版本',exact=True)).to_be_visible();page.keyboard.press('Escape')
        b('失败案例').click();b('查看案例').click();expect(page.get_by_text('人工标记（未改变评分） · 人工标记：需要更自然的多轮回复',exact=True)).to_be_visible()
        f('第 2 轮正确期望（可留空）').fill('expected follow');expect(b('加入回归集新版本')).to_be_disabled();b('保存回归用例草稿').click();expect(page.get_by_text('正确期望与回归标准已保存',exact=True)).to_be_visible()
        f('回归数据集').select_option(ds['id']);b('加入回归集新版本').click();expect(b('手动执行回归')).to_be_visible();page.screenshot(path=str(out/'05-失败案例与回归前置对话.png'),full_page=True)
        # This is a mock target: executing a regression exercises the existing task engine, no device.
        page.evaluate('window.scrollTo(0,0)')
        page.screenshot(path=str(out/'05-失败案例与回归前置对话.png'),full_page=True)
        b('手动执行回归').click();expect(page.get_by_text('已手动提交回归任务',exact=True)).to_be_visible()
        b('总览').click();f('统计来源').select_option('mock');expect(page.get_by_role('heading',name='评测趋势 · 模拟评测')).to_be_visible();expect(page.locator('canvas')).not_to_have_count(0)
        page.screenshot(path=str(out/'06-分来源总览.png'),full_page=True)
        # Freeze two real platform mock runs, not fabricated chart values.
        pair=ready(a,fixture_pair(a));page.goto(origin+'/#experiments');f('趋势基线').select_option(pair[0]['id']);expect(page.get_by_role('img',name='可比实验通过率及响应耗时趋势')).to_be_visible()
        page.screenshot(path=str(out/'07-可比实验历史趋势.png'),full_page=True)
        page.goto(origin+f"/#compare/{pair[0]['id']}/{pair[1]['id']}");expect(page.get_by_role('img',name='A/B总体及能力有效通过率')).to_be_visible();f('筛选质量转移').select_option('failed_passed');expect(page.locator('summary').filter(has_text='确认语').filter(has_text='不通过 → 通过')).to_be_visible()
        page.screenshot(path=str(out/'08-对比图与改善筛选.png'),full_page=True)
        page.set_viewport_size({'width':900,'height':1000});page.goto(origin+'/#datasets');expect(b('导入数据集')).to_be_visible()
        page.locator('.ux-dataset-item').filter(has_text='验收').click()
        expect(f('已发布版本').locator('option:checked')).to_have_text('版本 4')
        expect(page.locator('.ux-dataset-detail').get_by_text('网页保存的多轮',exact=True)).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        page.screenshot(path=str(out/'09-窄屏数据集.png'),full_page=True)
        assert not errors,errors
        browser.close()
