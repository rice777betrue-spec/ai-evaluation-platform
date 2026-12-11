"""Draft autofocus is committed before interaction, never a delayed focus steal."""
import os
from playwright.sync_api import sync_playwright, expect
from test_http import migrated, server, API


def test_template_focus_cannot_redirect_input(migrated):
    with server(*migrated) as http, sync_playwright() as pw:
        origin=str(http.base_url).rstrip('/')
        browser=pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        page=browser.new_page()
        page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(origin+'/') else r.abort())
        # Make any delayed template autofocus reproducible instead of relying on frame timing.
        page.goto(origin+'/#projects')
        page.get_by_label('项目名称',exact=True).fill('draft focus fixture')
        with page.expect_response(lambda r:r.url.endswith('/api/v1/projects') and r.request.method=='POST') as created:
            page.get_by_role('button',name='创建项目',exact=True).click()
        api=API(http,created.value.json()['data'])
        expect(page.get_by_role('combobox',name='当前项目')).to_have_value(api.project['id'])
        page.get_by_role('button',name='评分标准',exact=True).click()
        page.get_by_text('从模板创建',exact=True).click()
        expect(page.get_by_role('button',name='包含文本',exact=True)).to_be_visible()
        page.evaluate("() => { window.__draftFrames=[];window.requestAnimationFrame=f=>window.__draftFrames.push(f); }")
        page.get_by_role('button',name='包含文本',exact=True).click()
        name=page.get_by_label('指标名称',exact=True)
        value=page.get_by_label('评分标准或匹配值',exact=True)
        name.fill('必须包含 HELLO')
        value.fill('HELLO')
        page.evaluate('window.__draftFrames.splice(0).forEach(f=>f(performance.now()))')
        expect(value).to_be_focused()
        expect(name).to_have_value('必须包含 HELLO')
        expect(value).to_have_value('HELLO')
        page.get_by_role('button',name='保存指标草稿',exact=True).click()
        page.get_by_role('button',name='发布已保存草稿',exact=True).click()
        expect(page.get_by_text('版本已发布',exact=True)).to_be_visible()
        metric=api.do('GET','/metrics')[0]
        version=api.do('GET','/metrics/'+metric['id']+'/versions')[0]
        assert metric['name']=='必须包含 HELLO' and version['rule']['value']=='HELLO'
        browser.close()
