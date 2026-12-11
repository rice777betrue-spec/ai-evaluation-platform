"""UX-FIX-001: project boundaries, immutable prompt references and real browser geometry."""
import os
import pytest
from playwright.sync_api import expect, sync_playwright
from test_http import API, migrated, server


def test_project_and_prompt_lifecycle(migrated):
    with server(*migrated) as c:
        a, b = API(c), API(c)
        assert c.delete(a.base, headers=b.headers).status_code in (401,403,404)
        assert a.do('PATCH','/details',dict(name='edited',description='first'))['name']=='edited'
        assert a.do('GET','/profile')['description']=='first'
        b.do('DELETE',''); assert c.get(b.base+'/profile',headers=b.headers).status_code in (401,403,404)
        tid=a.post('/targets',dict(name='mock',adapter='mock.llm'))['id']
        p=a.post('/prompts',dict(name='P',content='first')); uri='/prompts/'+p['id']
        v=a.post(uri+'/publish',{})['id']; a.do('PUT','/default-prompt',dict(version_id=v,target_id=tid)); a.do('DELETE',uri,expect=409)
        assert a.do('PUT','/default-prompt',{})['prompt_version_id'] is None
        run=a.do('POST','/tasks',dict(target_id=tid,client_key='immutable',input='hi',prompt_version_id=v),202)
        a.do('PUT',uri+'/draft',{'content':'next'}); a.post(uri+'/publish',{}); a.do('DELETE',uri,expect=409);a.do('DELETE','',expect=409)
        assert a.do('GET','/runs/'+run['id'])['snapshot']['prompt']['content']=='first'
        p=a.post('/prompts',dict(name='spare',content='unused')); uri='/prompts/'+p['id'];a.post(uri+'/publish',{});a.do('DELETE',uri)
        assert all(x['prompt_id']!=p['id'] for x in a.do('GET','/prompt-versions'))


@pytest.mark.parametrize('width',[1280,1049,390])
def test_geometry_and_draft_return(migrated,width):
    with server(*migrated) as c, sync_playwright() as pw:
        a=API(c);browser=pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER']);p=browser.new_page(viewport=dict(width=width,height=900));p.goto(str(c.base_url).rstrip('/')+'/#projects'); f=lambda s:p.get_by_label(s,exact=True);b=lambda s:p.get_by_role('button',name=s,exact=True)
        f('已有项目令牌').fill(a.project['token']);b('重新授权').click();expect(p.get_by_text('已授权',exact=True)).to_be_visible();p.goto(str(c.base_url).rstrip('/')+'/#bench')
        top=p.locator('.bench>section');expect(top).to_have_count(3)
        p.evaluate('document.fonts.ready.then(()=>true)');geometry=lambda:top.evaluate_all('els=>els.map(e=>{const {x,y,width}=e.getBoundingClientRect();return [x,y+scrollY,width].map(Math.round)})')
        start=geometry(); f('测试输入').fill('hello '*100);b('去添加被测对象').click();f('对象名称').fill('模拟');b('注册对象').click();b('用此对象评测').click();expect(f('测试输入')).to_have_value('hello '*100);expect(f('被测对象').locator('option:checked')).to_have_text('模拟');expect(f('规则评分标准')).to_have_count(0)
        assert geometry()==start;mode=p.get_by_role('radio',name='只看回答');mode.focus();mode.press('ArrowRight');expect(p.get_by_role('radio',name='回答并评分')).to_be_checked();summary=p.locator('summary').filter(has_text='新建文本包含指标');summary.focus();summary.press('Enter');f('应包含文本').fill('hello');b('创建指标').click();expect(b('发送评测')).to_be_enabled();assert geometry()==start
        b('发送评测').click();expect(p.get_by_text('分数 1 / 1',exact=True)).to_be_visible();assert geometry()==start
        assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'); assert top.nth(1).evaluate('e=>e.scrollHeight>e.clientHeight') if width<=390 else True
        print('Measured width / (x,y,width) before and after:',width,start);browser.close()
