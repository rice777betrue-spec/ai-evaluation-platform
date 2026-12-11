from test_http import API, migrated, server
from test_dev003c_experiments import until


def test_case_spec_is_scoped_frozen_and_copied(migrated):
    with server(*migrated) as c:
        a,b=API(c),API(c)
        metric=lambda p:p.post('/metrics',dict(name='预期',rule=dict(kind='exact',value='never')))['id']
        mid=metric(a); foreign=metric(b); ds=a.post('/datasets',dict(name='能力库'))['id']; path=f'/datasets/{ds}/versions'
        spec=dict(entry='model',tags=['多轮','初始用户'],initial_state='合成空会话',metric_version_ids=[mid]); case=dict(name='问候',turns=['hi'],spec=spec)
        a.do('POST',path,dict(cases=[{**case,'spec':{**spec,'metric_version_ids':[foreign]}}]),404)
        v=a.post(path,dict(base_number=0,cases=[case])); assert v['cases'][0]['spec']==spec
        target=lambda adapter:a.post('/targets',dict(name='mock',adapter=adapter))['id']
        body=dict(client_key='spec-test',dataset_version_id=v['id'],target_id=target('mock.llm'),metric_version_ids=[mid]);a.do('POST','/tasks',{**body,'metric_version_ids':[]},422);a.do('POST','/tasks',{**body,'target_id':target('mock.business')},422)
        r=a.do('POST','/tasks',body,202);until(lambda:a.do('GET',f"/tasks/{r['id']}/progress")['lifecycle']=='completed');report=a.do('GET','/reports/tasks/'+r['id']);assert report['cases'][0]['plan']['spec']==spec
        failure=a.post('/failures',{'result_id':report['cases'][0]['id']});v2=a.post('/failures/'+failure['id']+'/publish',dict(dataset_id=ds,base_number=1));assert [x['spec'] for x in a.do('GET',f"/dataset-versions/{v2['version_id']}/cases")]==[spec,spec]
        assert a.do('GET',f"/dataset-versions/{v['id']}/cases")==v['cases'];assert a.do('GET','/reports/tasks/'+r['id'])==report


def test_project_defaults_deny_foreign_archived_and_mismatched_resources(migrated):
    with server(*migrated) as c:
        a,b=API(c),API(c); dataset=lambda p:p.post('/datasets',{'name':'隔离集'})['id'];d=dataset(a);other=dataset(b);v=a.case(d,['hi'])['version_id']
        original=a.do('GET','/profile'); assert original['dataset_id'] is None
        profile=dict(description='本机模拟',project_type='文本',dataset_id=d,dataset_version_id=v)
        saved=a.do('PUT','/profile',profile);a.do('PUT','/profile',{**profile,'dataset_id':other},404);a.do('PUT','/profile',{**profile,'dataset_id':dataset(a)},422)
        a.do('PUT','/profile',{**profile,'token':'not-a-resource'},422);assert a.do('GET','/profile')==saved and b.do('GET','/profile')==original
        a.do('POST','/archive',{});a.do('PUT','/profile',{},409);assert a.do('GET','/profile')==saved


def test_catalog_is_public_metadata_not_project_consent(migrated):
    import json, os
    from playwright.sync_api import sync_playwright, expect
    env,path=migrated;url='http://127.0.0.1:9111';item=dict(endpoint=url,model='fixture')
    with server(dict(env,AI_EVAL_JUDGE_ORIGINS=url,AI_EVAL_PUBLIC_JUDGE_CATALOG=json.dumps([item])),path) as c, sync_playwright() as pw:
        a,b=API(c),API(c);a.do('PUT','/judge-settings',{**item,'model':'private-model','credential':'synthetic-only','authorized':True});assert b.do('GET','/model-catalog')==[item] and b.do('GET','/judge-settings')=={}
        browser=pw.chromium.launch(executable_path=os.getenv('AI_EVAL_BROWSER'));p=browser.new_page();p.goto(str(c.base_url).rstrip('/')+'/#projects');f=lambda n:p.get_by_label(n,exact=True);btn=lambda n:p.get_by_role('button',name=n,exact=True)
        f('已有项目令牌').fill(b.project['token']);btn('重新授权').click();expect(p.get_by_text('已授权',exact=True)).to_be_visible();btn('模型配置').click();p.get_by_text('使用共享连接',exact=True).click();f('公开连接').select_option(index=1);expect(f('默认模型')).to_have_value('fixture');expect(f('允许本项目用此模型评分')).not_to_be_checked();expect(f('API Key')).to_have_value('');assert b.do('GET','/judge-settings')=={};btn('保存模型配置').click();expect(p.get_by_text('配置版本 1')).to_be_visible();b.do('POST','/judge-settings/check',{},409);browser.close()
    with server(dict(env,AI_EVAL_JUDGE_ORIGINS=url,AI_EVAL_PUBLIC_JUDGE_CATALOG=json.dumps([{**item,'credential':'synthetic-only'}])),path) as c:
        API(c,b.project).do('GET','/model-catalog',expect=422)


def test_trend_keeps_repeats_and_separates_incompatible_data(migrated):
    from test_dev003c_experiments import ready,fixture_pair
    with server(*migrated) as c:
        a=API(c);body=fixture_pair(a);l,r=ready(a,body);third=a.post(f"/experiments/{l['id']}/repeat",{'client_key':'repeat-trend'});until(lambda:a.do('GET',f"/tasks/{third['run_id']}/progress")['lifecycle']=='completed');foreign_pair=ready(a,fixture_pair(a));path='/overview/trend/'+l['id'];points=a.do('GET',path);API(c).do('GET',path,expect=404);assert len(points)==5 and [p['created_at'] for p in points]==sorted(p['created_at'] for p in points);by={p['id']:p for p in points}
        for eid in (l['id'],r['id'],third['id']):
            point=by[eid];assert not point['reasons'] and point['metrics'][body['metric_version_ids'][0]]['valid']==2
        for e in foreign_pair: assert '数据集版本不一致' in by[e['id']]['reasons'] and not by[e['id']]['metrics']
