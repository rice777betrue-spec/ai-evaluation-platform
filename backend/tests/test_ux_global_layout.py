"""Cross-page visual geometry on disposable mock data; never contact a device."""
import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright
from test_http import API, migrated, server  # noqa: F401
from test_dev003c_experiments import fixture_pair, ready


@pytest.mark.parametrize('width', [1440, 1049, 390])
def test_every_page_controls_spacing_and_responsive_layout(migrated, width):
    with server(*migrated) as c, sync_playwright() as pw:
        a = API(c)
        pair = ready(a, fixture_pair(a))
        a.post('/targets', {'name':'隔离业务模拟器','adapter':'mock.business'})
        prompt = a.post('/prompts', {'name':'视觉测试 Prompt','content':'第一版'})
        a.post('/prompts/'+prompt['id']+'/publish', {})
        a.do('PUT','/prompts/'+prompt['id']+'/draft', {'content':'第二版'})
        a.post('/prompts/'+prompt['id']+'/publish', {})
        connection = a.post('/connections', {'name':'仅布局检查的设备草稿','adapter':'xiyue.model',
            'base_url':'https://layout-only.invalid:18443/eval/v1'})
        report = a.do('GET','/reports/tasks/'+pair[0]['run_id'])
        failed = next(x for x in report['cases'] if x['assessment']=='failed')
        failure = a.post('/failures', {'result_id':failed['id']})
        trace = a.do('GET','/trace-search')[0]['id']
        origin = str(c.base_url).rstrip('/')
        browser = pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        page = browser.new_page(viewport={'width':width,'height':960},locale='zh-CN')
        errors, external, measurements = [], [], []
        page.on('pageerror', lambda e: errors.append(str(e)))
        def allow_local(route):
            if route.request.url.startswith(origin+'/') or route.request.url.startswith('blob:'):
                route.continue_()
            else:
                external.append(route.request.url); route.abort()
        page.route('**/*', allow_local)
        button = lambda s: page.get_by_role('button',name=s,exact=True)
        field = lambda s: page.get_by_label(s,exact=True)
        page.goto(origin+'/#projects')
        field('已有项目令牌').fill(a.project['token']); button('重新授权').click()
        expect(field('当前项目')).to_have_value(a.project['id'])
        output = Path(os.environ.get('AI_EVAL_LAYOUT_SHOTS','artifacts/qa/global-layout'))/str(width)
        output.mkdir(parents=True,exist_ok=True)

        def check(name):
            page.evaluate('document.fonts.ready.then(()=>true)')
            page.mouse.move(0,0)
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'), name
            controls = page.locator('.content .btn:not(.primary):not(.ghost), .content input:not([type=checkbox]):not([type=radio]), .content select, .content textarea').evaluate_all('''els => els.filter(e=>e.getBoundingClientRect().height).map(e=>({
              name:e.getAttribute('aria-label')||e.closest('label')?.textContent||e.textContent,
              border:getComputedStyle(e).borderColor,opacity:getComputedStyle(e).opacity,
              disabled:e.disabled,height:e.getBoundingClientRect().height}))''')
            for item in controls:
                assert item['border']=='rgb(222, 222, 222)', (name,item)
                if item['disabled']: assert item['opacity']=='1', (name,item)
            # Button clusters keep a gap on the same row and after wrapping.
            groups = page.locator('.actions,.project-list-actions').evaluate_all('''els=>els.map(g=>[...g.querySelectorAll(':scope>.btn')]
              .filter(e=>e.getBoundingClientRect().height).map(e=>e.getBoundingClientRect().toJSON()))''')
            for group in groups:
                for prev,nxt in zip(group,group[1:]):
                    if abs(prev['y']-nxt['y'])<1:
                        assert nxt['left']-prev['right']>=7, (name,group)
                    else:
                        assert nxt['top']-prev['bottom']>=7, (name,group)
            # Each row of the shared form grid aligns control bottoms even for long labels.
            grids = page.locator('.columns,.judge-pair,.credential-files').evaluate_all('''els=>els.map(g=>[...g.querySelectorAll(':scope>.field')].map(f=>({
              field:f.getBoundingClientRect().toJSON(),control:f.querySelector('input,select,textarea')?.getBoundingClientRect().toJSON()
            })).filter(x=>x.control?.height))''')
            for grid in grids:
                for left,right in zip(grid,grid[1:]):
                    if abs(left['field']['y']-right['field']['y'])<1:
                        assert abs(left['control']['bottom']-right['control']['bottom'])<1, (name,grid)
            if width>=1049:
                lines=page.locator('.line,.judge-add').evaluate_all('''els=>els.map(g=>[...g.querySelectorAll(':scope>.field>input,:scope>.field>select,:scope>.btn')]
                  .filter(e=>e.getBoundingClientRect().height).map(e=>e.getBoundingClientRect().toJSON()))''')
                for line in lines:
                    if len(line)>1:
                        assert max(x['bottom'] for x in line)-min(x['bottom'] for x in line)<1,(name,line)
                        assert max(x['height'] for x in line)-min(x['height'] for x in line)<1,(name,line)
            measurements.append({'page':name,'width':width,'controls':len(controls),'groups':groups,'grids':grids})
            page.screenshot(path=str(output/(name+'.png')),full_page=True)

        routes = [('overview','总览'),('model-eval','模型评测'),('business-eval','业务评测'),
            ('tasks','批量评测'),('experiments','版本对比'),('datasets','测试数据集'),('metrics','评分标准'),
            ('prompts','Prompt 管理'),('traces','运行记录'),('reports','评测报告'),('failures','失败案例'),
            ('projects','项目管理'),('connections','接入管理'),('judge-models','模型配置')]
        for route,title in routes:
            page.goto(origin+'/#'+route)
            expect(page.get_by_role('heading',level=1)).to_have_text(title)
            page.wait_for_function("!document.querySelector('.content')?.textContent.includes('正在读取')")
            check(route)
            if route=='projects':
                button('编辑项目资料').click();check('project-edit');button('取消编辑').click()
                button('查看项目配置').click();expect(field('项目描述')).to_be_visible();check('project-profile')
            elif route=='experiments':
                button('新建 A/B 实验').click();check('experiment-form')
            elif route=='datasets':
                button('客服回归').click()
                field('已发布版本').select_option(index=1)
                expect(page.get_by_text('确认语',exact=True)).to_be_visible()
                page.get_by_text('导出用例',exact=True).click();check('dataset-version')
            elif route=='prompts':
                field('选择 Prompt').select_option(label='视觉测试 Prompt')
                expect(field('Prompt 内容')).to_have_value('第二版');check('prompt-versions')
            elif route=='judge-models':
                button('＋ 手动添加').click();check('judge-add')
            elif route=='connections':
                page.get_by_text('认证凭据管理 · mTLS',exact=True).click();check('credentials')
                # Native file buttons must fit inside the input with equal top/bottom inset.
                files=page.locator('.credential-files input[type=file]').evaluate_all('''els=>els.map(e=>{
                  const s=getComputedStyle(e),b=getComputedStyle(e,'::file-selector-button');
                  return {height:e.getBoundingClientRect().height,top:parseFloat(s.paddingTop),
                    bottom:parseFloat(s.paddingBottom),border:parseFloat(s.borderTopWidth)+parseFloat(s.borderBottomWidth),
                    button:parseFloat(b.height),line:parseFloat(s.lineHeight),align:b.verticalAlign};
                })''')
                assert len(files)==3
                for f in files:
                    assert f['top']==f['bottom']==4, (width,f)
                    assert abs(f['height']-f['border']-f['top']-f['bottom']-f['button'])<.1, (width,f)
                    assert f['line']==f['button']==28 and f['align']=='top', (width,f)
                # The import action must remain below every file field, including wrapped grids.
                spacing=page.locator('.credential-files').evaluate('''grid=>{
                  const action=grid.nextElementSibling.querySelector('button').getBoundingClientRect();
                  const fields=[...grid.querySelectorAll('input')].map(e=>e.getBoundingClientRect());
                  return {gap:action.top-Math.max(...fields.map(r=>r.bottom)),
                    left:action.left-grid.getBoundingClientRect().left};
                }''')
                assert 15.9 <= spacing['gap'] <= 16.1, (width,spacing)
                assert abs(spacing['left'])<1, (width,spacing)
                expect(button('导入认证凭据')).to_be_disabled()
                button('旧版测试授权记录').click()
                page.get_by_text('管理员录入已批准的本轮窗口',exact=True).click();check('window-form')
        # Detail routes remain usable; no task is launched from these pages.
        for route, name, ready_text in [
            ('report/'+pair[0]['run_id'],'report-detail','各指标表现'),
            ('tasks/'+pair[0]['run_id'],'task-detail','任务详情'),
            ('compare/'+pair[0]['id']+'/'+pair[1]['id'],'comparison','逐条用例差异'),
            ('failures/'+failure['id'],'failure-detail','原因与处理状态'),
            ('traces/'+trace,'trace-detail','请求详情 · 模拟数据 · mock')]:
            page.goto(origin+'/#'+route)
            expect(page.get_by_role('heading',name=ready_text,exact=True)).to_be_visible()
            check(name)
        (output/'measurements.json').write_text(json.dumps(measurements,ensure_ascii=False,indent=2),encoding='utf-8')
        assert not external and not errors
        saved = next(x for x in a.do('GET','/connections') if x['id']==connection['id'])
        assert saved['state'] in ('draft','waiting_window')
        browser.close()

