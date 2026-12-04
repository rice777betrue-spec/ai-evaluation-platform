"""Control and crash recovery at an observed dispatch, never a wall-clock guess."""
import os
import time
from test_http import API, ROOT, server, migrated


def gated(migrated):
    env, path = migrated
    env = dict(env, PYTHONPATH=env['PYTHONPATH']+os.pathsep+str(ROOT/'backend/tests'), GATE_DIR=str(path.parent))
    return server(env, path, 'gated_app:app')


def until(check):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if check(): return
        time.sleep(.04)
    assert check(), 'expected event not observed'


def log(root):
    path = root / 'dispatched'
    return path.read_text('utf8').splitlines() if path.exists() else []


def plan(a, texts):
    t = a.post('/targets',dict(name='synthetic',adapter='mock.llm'))
    d = a.post('/datasets',dict(name='synthetic'))
    v = a.post('/datasets/'+d['id']+'/versions',dict(cases=[dict(name=x,turns=[x]) for x in texts]))
    return dict(client_key='first',target_id=t['id'],dataset_version_id=v['id'],case_ids=[c['id'] for c in v['cases']],timeout_ms=30000)


def test_controls_live_at_case_boundary(migrated,tmp_path):
    with gated(migrated) as c:
        a,b=API(c),API(c)
        assert a.do('GET','/overview')['coverage'] is None
        body=plan(a,['gate1','gate2','unused']);body['case_ids'].pop()
        rid=a.do('POST','/tasks',body,202)['id']; path='/tasks/'+rid
        until(lambda: log(tmp_path)==['gate1'])
        assert a.do('POST','/tasks',body,202)['id']==rid
        a.do('POST','/tasks',dict(body,timeout_ms=35000),409)
        b.do('POST',path+'/control/stop',expect=404)
        assert b.post('/datasets',dict(name='while running'))['name']=='while running'
        assert a.do('POST',path+'/control/pause')['lifecycle']=='pausing'
        assert a.do('GET',path+'/progress')['running']==1
        (tmp_path/'gate1').touch()
        until(lambda: a.do('GET',path+'/progress')['lifecycle']=='paused')
        assert a.do('GET',path+'/progress')['executed']==1 and log(tmp_path)==['gate1']
        a.do('POST',path+'/control/resume');until(lambda: log(tmp_path)==['gate1','gate2'])
        assert a.do('POST',path+'/control/stop')['lifecycle']=='stopping'
        assert a.do('GET',path+'/progress')['lifecycle']=='stopping'
        (tmp_path/'gate2').touch();until(lambda: a.do('GET',path+'/progress')['lifecycle']=='stopped')
        s=a.do('GET',path+'/progress'); assert s['executed']==s['planned']==2 and s['pass_rate'] is None
        assert log(tmp_path)==['gate1','gate2']


def test_crash_no_replay_and_manual_regression(migrated,tmp_path):
    with gated(migrated) as c:
        a=API(c); project=a.project; body=plan(a,['first','gate2','third'])
        rid=a.do('POST','/tasks',body,202)['id']; path='/tasks/'+rid
        until(lambda: log(tmp_path)==['first','gate2'])
    with gated(migrated) as c:
        a=API(c,project);s=a.do('GET',path+'/progress')
        assert (s['lifecycle'],s['unknown'],s['pending'],s['executed'])==('interrupted',1,1,2)
        rs={r['case_id']:r['execution'] for r in a.do('GET','/runs/'+rid+'/case-results')}
        assert [rs[k] for k in body['case_ids']]==['succeeded','unknown','pending']
        assert a.do('POST','/tasks',body,202)['id']==rid
        a.do('POST',path+'/repeat',dict(client_key='safe',selection='safe_errors'),409)
        assert log(tmp_path)==['first','gate2']; (tmp_path/'gate2').touch()
        result=a.do('POST',path+'/repeat',dict(client_key='manual',selection='regression'),202)
        assert result['id']!=rid and result['snapshot']['parent']==rid
        until(lambda: a.do('GET','/tasks/'+result['id']+'/progress')['lifecycle']=='completed')
        assert log(tmp_path)[2:]==['first','gate2','third']


def test_only_confirmed_non_dispatch_repeatable(migrated,tmp_path):
    with gated(migrated) as c:
        a=API(c); body=plan(a,['first','not-accepted']); rid=a.do('POST','/tasks',body,202)['id']
        path='/tasks/'+rid; until(lambda: a.do('GET',path+'/progress')['lifecycle']=='completed')
        p=a.do('GET',path+'/progress');assert p['execution_errors']==1 and p['failed']==0
        retry=a.do('POST',path+'/repeat',dict(client_key='retry',selection='safe_errors'),202)
        assert retry['snapshot']['request']['case_ids']==body['case_ids'][1:]
        until(lambda: a.do('GET','/tasks/'+retry['id']+'/progress')['lifecycle']=='completed')
        assert log(tmp_path)==['first']


def test_legacy_submit_returns_at_pause(migrated,tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    with gated(migrated) as c, ThreadPoolExecutor(1) as pool:
        a=API(c); body=plan(a,['gate1'])
        metric=a.post('/metrics',dict(name='synthetic',rule=dict(kind='contains',value='previous=')))
        response=pool.submit(a.post,'/runs',dict(target_id=body['target_id'],case_id=body['case_ids'][0],
                             metric_version_ids=[metric['id']],timeout_ms=30000))
        until(lambda: log(tmp_path)==['gate1']); rid=a.do('GET','/tasks')[0]['id']
        assert a.do('POST',f'/tasks/{rid}/control/pause')['lifecycle']=='pausing'
        (tmp_path/'gate1').touch()
        assert response.result(timeout=5)['lifecycle']=='paused'
        assert a.do('GET',f'/runs/{rid}/case-results')[0]['execution']=='succeeded'


def test_reconcile_respects_persisted_boundary(migrated,tmp_path):
    import sqlite3
    with gated(migrated) as c:
        a=API(c); project=a.project; body=plan(a,['first']); ids=[]
        for key in ('pausing','stopping'):
            rid=a.do('POST','/tasks',dict(body,client_key=key),202)['id'];ids.append(rid)
            until(lambda: a.do('GET',f'/tasks/{rid}/progress')['lifecycle']=='completed')
    with sqlite3.connect(migrated[1]) as db:
        db.executemany("UPDATE runs SET lifecycle=?,execution='running' WHERE id=?", zip(('pausing','stopping'),ids))
    with gated(migrated) as c:
        a=API(c,project)
        for rid,expected in zip(ids,('paused','stopped')):
            s=a.do('GET',f'/tasks/{rid}/progress');assert (s['lifecycle'],s['executed'],s['not_executed'])==(expected,1,0)
            assert a.do('GET',f'/runs/{rid}/case-results')[0]['execution']=='succeeded'
        assert log(tmp_path)==['first','first']
