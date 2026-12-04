from test_http import API,migrated,server

def test_prompt_freeze(migrated):
    with server(*migrated) as c:
        a=API(c); p=a.post('/prompts',dict(name='P',content='first')); uri='/prompts/'+p['id']; v=a.post(uri+'/publish',{}); a.do('PUT',uri+'/draft',{'content':'second'}); w=a.post(uri+'/publish',{}); assert '+second' in a.do('GET',uri+f"/diff?left={v['id']}&right={w['id']}")
        def body(adapter): return dict(target_id=a.post('/targets',dict(name='mock',adapter=adapter))['id'],client_key=adapter,input='q',prompt_version_id=v['id'])
        a.do('POST','/tasks',body('mock.business'),422); r=a.do('POST','/tasks',body('mock.llm'),202); assert r['snapshot']['prompt']['content']==r['snapshot']['request']['config']['system_prompt']=='first'; API(c).do('POST',uri+'/publish',{},404)
