import os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from test_http import API,migrated,server,ROOT

def test_b_authoring_and_trace(migrated):
    env,path=migrated; origin='http://127.0.0.1:9111'; shots=Path(os.environ.get('AI_EVAL_B_SHOTS',ROOT/'artifacts/qa/b'));shots.mkdir(parents=True,exist_ok=True)
    with server(dict(env,AI_EVAL_JUDGE_ORIGINS=origin),path) as c,sync_playwright() as pw:
        a=API(c);a.post('/targets',dict(name='业务模拟器',adapter='mock.business'));p=pw.chromium.launch(executable_path=os.environ.get('AI_EVAL_BROWSER')).new_page(viewport={'width':1440,'height':960},locale='zh-CN');p.set_default_timeout(8000);p.on('dialog',lambda d:d.accept());errors=[];p.on('pageerror',lambda e:errors.append(str(e)));base=str(c.base_url).rstrip('/');p.route('**/*',lambda r:r.continue_() if r.request.url.startswith(base+'/') else r.abort());p.goto(base+'/#projects');b=lambda n:p.get_by_role('button',name=n,exact=True);f=lambda n:p.get_by_label(n,exact=True)
        def snap(name):p.screenshot(path=str(shots/(name+'.png')),animations='disabled')
        f('已有项目令牌').fill(a.project['token']);b('重新授权').click();b('Prompt 管理').click();f('Prompt 名称').fill('客服简洁回答');f('Prompt 内容').fill('简洁回答，不虚构信息。');b('保存 Prompt 草稿').click();b('发布 Prompt').click();expect(p.get_by_text('已发布测试版本')).to_be_visible();f('Prompt 内容').fill('简洁回答。\n缺少证据时请明确说明。');b('保存 Prompt 草稿').click();b('发布 Prompt').click();f('基准版本').select_option(index=1);f('比较版本').select_option(index=2);expect(p.get_by_text('+缺少证据时请明确说明。',exact=False)).to_be_visible();p.get_by_role('heading',name='测试 Prompt',exact=True).evaluate("e=>e.scrollIntoView({block:'start'})");snap('03-prompt-diff')
        b('模型配置').click();f('API 请求地址').fill(origin);f('默认模型').fill('synthetic-demo');b('保存模型配置').click();expect(p.get_by_text('配置版本 1')).to_be_visible();snap('04-judge')
        b('评分标准').click();p.get_by_text('从模板创建',exact=True).click();b('包含文本').click();f('指标名称').fill('回复包含确认语');f('评分标准或匹配值').fill('确认');b('保存指标草稿').click();b('发布已保存草稿').click();expect(p.get_by_text('版本已发布')).to_be_visible();f('试运行问题').fill('可以继续吗？');f('试运行回复').fill('确认，可以继续。');b('测试指标').click();expect(p.get_by_text('试运行完成')).to_be_visible();p.evaluate('window.scrollTo(0,0)');snap('02-metrics')
        b('业务评测').click();f('被测对象').select_option(label='业务模拟器');f('测试输入').fill('remember 合成演示');b('发送评测').click();b('查看本轮链路').click();expect(p.get_by_role('dialog',name='本轮调用链')).to_be_visible();p.locator('.ux-span-row').filter(has_text='memory').click();expect(p.get_by_role('heading',name='节点详情 · memory')).to_be_visible();snap('01-trace');expect(p.locator('.ux-span-row')).to_have_count(4);p.keyboard.press('Escape');b('运行记录').click();b('查看链路').click();expect(p.get_by_role('heading',name='请求详情 · 模拟数据 · mock')).to_be_visible();b('同一会话').click();expect(b('清除会话筛选')).to_be_visible();b('关联任务').click();b('逐轮结果').click();b('第 1 轮链路').click();expect(p.get_by_role('heading',name='请求详情 · 模拟数据 · mock')).to_be_visible();assert not errors


def test_demo_button_uses_new_project(migrated):
    with server(*migrated) as c, sync_playwright() as pw:
        page=pw.chromium.launch(executable_path=os.environ.get('AI_EVAL_BROWSER')).new_page();page.goto(str(c.base_url).rstrip('/')+'/#projects');page.get_by_role('button',name='创建合成演示项目',exact=True).click();expect(page.get_by_text('已执行 2 / 2',exact=False)).to_be_visible(timeout=15000);page.get_by_role('button',name='运行记录',exact=True).click();expect(page.get_by_role('button',name='查看链路').first).to_be_visible();page.get_by_label('搜索追踪').fill('recall');expect(page.get_by_role('button',name='查看链路')).to_have_count(1)
