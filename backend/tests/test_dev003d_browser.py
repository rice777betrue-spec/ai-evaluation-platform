"""One UI journey: all writes via controls, HTTP reads only corroborate completion."""
import os
from playwright.sync_api import sync_playwright, expect
from test_http import API, ROOT, migrated, server
from test_dev002_queue import until


def test_full_repair_loop(migrated):
    shots = ROOT / 'artifacts/qa/screens-d'; shots.mkdir(parents=True,exist_ok=True)
    with server(*migrated) as c, sync_playwright() as pw:
        base=str(c.base_url).rstrip('/')
        browser=pw.chromium.launch(executable_path=os.getenv('AI_EVAL_BROWSER'))
        p=browser.new_page(viewport={'width':1440,'height':1000},locale='zh-CN');p.set_default_timeout(12000)
        p.route('**/*',lambda r:r.continue_() if r.request.url.startswith((base+'/', 'blob:')) else r.abort()); errors=[]
        p.on('pageerror',lambda e:errors.append(str(e)));p.on('dialog',lambda d:d.accept())
        b=lambda n:p.get_by_role('button',name=n,exact=True); f=lambda n:p.get_by_label(n,exact=True)
        def snap(n):
            p.evaluate('window.scrollTo(0,0)');p.screenshot(path=str(shots/(n+'.png')),animations='disabled');print('UI evidence:',n,flush=True)
        p.goto(base+'/#projects');expect(p.locator('nav button')).to_have_count(14);expect(p.locator('nav > div').last.get_by_role('button')).to_have_text(['项目管理','接入管理','模型配置']);expect(p.locator('nav small')).to_have_text(['评测','评测资源','结果分析','设置'])
        f('项目名称').fill('文本规范化 · 模拟验收');
        with p.expect_response(lambda r:r.url.endswith('/api/v1/projects') and r.request.method=='POST') as created:b('创建项目').click()
        a=API(c,created.value.json()['data']); f('对象名称').fill('隔离文本模拟器');b('注册对象').click();expect(p.get_by_text('已注册模拟对象')).to_be_visible()
        snap('09-projects');b('Prompt 管理').click();f('Prompt 名称').fill('规范化测试');f('Prompt 内容').fill('保留输入。');b('保存 Prompt 草稿').click();b('发布 Prompt').click();expect(p.get_by_text('已发布测试版本')).to_be_visible()
        b('评分标准').click();p.get_by_text('从模板创建',exact=True).click();b('包含文本').click();f('指标名称').fill('应包含大写问候');f('评分标准或匹配值').fill('HELLO');expect(f('指标名称')).to_have_value('应包含大写问候');expect(f('评分标准或匹配值')).to_have_value('HELLO');b('保存指标草稿').click();b('发布已保存草稿').click();expect(p.get_by_text('版本已发布')).to_be_visible();snap('06-metrics')
        b('测试数据集').click();b('新建数据集').click();f('新数据集名称').fill('问候语回归集');b('创建数据集').click();expect(p.get_by_text('数据集已创建')).to_be_visible()
        b('模型评测').click();p.get_by_role('radio',name='多轮',exact=True).check();f('被测对象').select_option(label='隔离文本模拟器');p.locator('summary').filter(has_text='高级配置').click();f('测试 Prompt 版本').select_option(index=1);p.get_by_role('radio',name='回答并评分').check();f('规则评分标准').select_option(index=1)
        for i,(text,prev) in enumerate([('hello','(none)'),('hello again','hello')]):
            f('测试输入').fill(text);b('发送评测').click();expect(p.get_by_text('previous='+prev,exact=False).last).to_be_visible()
        b('保存本轮用例').click();f('保存至数据集').select_option(index=1);f('用例名称').fill('双轮问候');b('保存为用例').click();expect(p.get_by_text('已保存为新数据集版本')).to_be_visible();snap('02-bench');p.keyboard.press('Escape')
        b('测试数据集').click();b('问候语回归集').click();f('已发布版本').select_option(index=1);b('编辑新版本').click();f('能力类别').select_option('多轮对话');p.get_by_text('用例适配与初始条件',exact=True).click();f('适用入口').select_option('model');f('自由标签（用逗号分隔）').fill('手动回归，双轮');f('初始状态声明').fill('独立模拟会话');p.get_by_role('group',name='用例要求的指标版本').get_by_role('checkbox').first.check();p.locator('.case details[open]').screenshot(path=str(shots/'05b-case-editor.png'));f('参考答案（可选）').first.fill('HELLO');b('发布版本').click();expect(p.get_by_text('新版本已发布')).to_be_visible();snap('05-datasets')
        b('项目管理').click();b('查看项目配置').click();f('项目描述').fill('独立合成验收，不代表真实评分');f('项目类型').fill('直接模型');f('默认对象').select_option(index=1);f('默认 Prompt 版本').select_option(index=1);f('默认数据集').select_option(index=1);f('默认数据集版本').select_option(label='版本 2');f('默认指标版本').select_option(index=1);b('保存项目配置').click();expect(p.get_by_text('已保存项目配置')).to_be_visible();f('项目描述').scroll_into_view_if_needed();p.screenshot(path=str(shots/'09b-project-profile.png'));profile=a.do('GET','/profile')
        b('批量评测').click();b('新建任务').click();expect(f('任务目标')).to_have_value(profile['target_id']);expect(f('测试 Prompt 版本')).to_have_value(profile['prompt_version_id']);f('任务目标').select_option(index=1);f('测试 Prompt 版本').select_option(index=1);b('下一步').click();expect(f('任务数据集')).to_have_value(profile['dataset_id']);expect(f('数据集版本')).to_have_value(profile['dataset_version_id']);f('任务数据集').select_option(index=1);f('数据集版本').select_option(label='版本 2');b('下一步').click();expect(f('评分指标')).to_have_value(profile['metric_version_id']);f('评分指标').select_option(index=1);b('下一步').click();b('提交批量评测').click();expect(p.get_by_text('已执行 1 / 1',exact=False)).to_be_visible();snap('03-tasks');b('逐轮结果').click();b('第 1 轮链路').click();expect(p.get_by_role('heading',name='请求详情 · 模拟数据 · mock')).to_be_visible();snap('07-traces')
        b('版本对比').click();b('新建 A/B 实验').click();f('共同数据集').select_option(index=1);f('共同数据版本').select_option(label='版本 2');f('共同指标版本').select_option(index=1)
        for i in (0,1):f('评测对象').nth(i).select_option(index=1);f('Prompt 快照').nth(i).select_option(index=1)
        f('推理参数 JSON（可留空）').nth(1).fill('{"temperature":1}');b('创建一对任务').click();expect(b('对比所选实验')).to_be_enabled();until(lambda:all(t['lifecycle']=='completed' for t in a.do('GET','/tasks')));b('对比所选实验').click();expect(p.locator('summary').filter(has_text='不通过 → 通过')).to_be_visible();snap('04-experiments')
        b('版本对比').click();p.get_by_role('row').filter(has_text='基线 A').get_by_role('button',name='任务报告').click();p.locator('summary').filter(has_text='双轮问候').click();snap('08-reports');b('保存失败案例').click();b('确认保存失败案例').click();expect(p.get_by_text('已保存到失败案例库',exact=True)).to_be_visible();b('失败案例').click();b('查看案例').click();f('推测原因').fill('原配置未规范化小写输入。');b('保存处理记录').click();f('回归数据集').select_option(index=1);b('加入回归集新版本').click();f('回归推理参数 JSON').fill('{"temperature":1}');b('手动执行回归').click();expect(b('回归报告')).to_be_visible();until(lambda:all(t['lifecycle']=='completed' for t in a.do('GET','/tasks')));b('刷新回归结果').click();expect(p.get_by_text('已完成 · 通过',exact=False)).to_be_visible();f('处理状态').select_option('fixed');b('保存处理记录').click();expect(p.locator('.badge').filter(has_text='已修复').first).to_be_visible();snap('08b-fixed')
        b('总览').click();expect(p.get_by_role('heading',name='最近完成')).to_be_visible();snap('01-overview');b('版本对比').click();f('趋势基线').select_option(label='基线 A');expect(f('趋势指标')).to_be_visible();f('趋势指标').select_option(index=1);expect(p.get_by_role('img',name='可比实验通过率及响应耗时趋势')).to_be_visible();snap('01b-trends');assert not errors;browser.close()
