from test_http import API,migrated,server

def test_authoring(migrated):
    with server(*migrated) as c:
        a=API(c); rule={'kind':'contains','value':'yes','critical':True}; d=a.post('/metric-drafts',dict(name='check',rule=rule)); uri='/metric-drafts/'+d['id']; API(c).do('PUT',uri,rule,404)
        assert {v['rule']['kind'] for v in a.do('GET','/metric-library')['public']} >= {'exact','contains','not_contains','regex','field_exists','behavior','ai_geval'}
        v=a.post(uri+'/publish',{}); a.do('POST',uri+'/publish',{},409); rule['value']='no'; a.do('PUT',uri,rule); w=a.post(uri+'/publish',{}); assert w['number']==2 and v['rule']['value']=='yes'
        assert a.do('POST','/metric-trial',dict(rule=rule,question='?',output='no'))['status']=='passed'
