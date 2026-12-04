"""Hybrid acceptance: ephemeral loopback, synthetic replies only, no model accounts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
import subprocess
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from app.evaluation import providers
from app.evaluation.rules import aggregate
from app.schemas import Rule
from test_http import API, migrated, server


def instant(a):
    target=a.post('/targets',dict(name='synthetic',adapter='mock.llm'))
    mid=a.post('/metrics',dict(name='AI',rule=dict(kind='ai_geval',value='Answer relevance',threshold=.7)))['id']
    rule=a.post('/metrics',dict(name='text',rule=dict(kind='contains',value='previous=')))['id']
    task=a.do('POST','/tasks',dict(client_key='one',target_id=target['id'],input='Synthetic question',metric_version_ids=[rule,mid]),202)
    rid=task['id']; end=monotonic()+60
    while a.do('GET',f'/tasks/{rid}/progress')['lifecycle']!='completed':
        assert monotonic()<end; sleep(.05)
    return rid,mid


def result(a,rid):
    cr,=a.do('GET',f'/runs/{rid}/case-results'); detail=a.do('GET','/case-results/'+cr['id']); turn,=detail['turns']
    return cr,turn,{s['provider']:s for s in turn['scores']}


def test_hybrid_without_model_and_recovery(migrated):
    env,path=migrated; env=dict(env,AI_EVAL_JUDGE_AUTHORIZED='0')
    with server(env,path) as c:
        a=API(c); project=a.project; rid,mid=instant(a); cr,t,s=result(a,rid)
        assert (cr['execution'],cr['assessment'],t['source'])==('succeeded','unscored','mock')
        assert (s['rules']['status'],s['rules']['score'])==('passed',1)
        ai=s['deepeval']; assert (ai['error_code'],ai['status'],ai['score'],ai['duration_ms'])==('judge_unavailable','unscored',None,None)
        assert ai['reason'] and ai['judge_config']['threshold']==.7
        endpoint=f'/tasks/{rid}/scores'; body=dict(metric_version_id=mid)
        assert a.do('POST',endpoint,body)==ai
        API(c).do('POST',endpoint,body,404)
    with server(env,path) as c:
        a=API(c,project); assert result(a,rid)[2]==s
    # Simulate the durable marker left by a process failure after dispatch.
    with closing(sqlite3.connect(path)) as db:
        db.execute("update metric_results set status='judging', error_code=NULL where id=?",(ai['id'],)); db.commit()
    with server(env,path) as c:
        a=API(c,project); score=a.do('POST',endpoint,body)
        assert (score['status'],score['error_code'],score['score'])==('judge_unknown','judge_interrupted',None)
        assert result(a,rid)[0]['assessment']=='judge_unknown'


def test_sdk_http_rescore_after_authorization(migrated):
    env,path=migrated
    with server(dict(env,AI_EVAL_JUDGE_AUTHORIZED='0'),path) as c:
        a=API(c); project=a.project; rid,mid=instant(a); _,before,_=result(a,rid)
    seen=[]; entered=Event(); release=Event()
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path,json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            entered.set(); release.wait(10)
            data=json.dumps({'choices':[{'message':{'content':json.dumps({'score':8,'reason':'synthetic SDK transport fixture'})}}]}).encode()
            self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        def log_message(self,*args): pass
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as stub:
        thread=Thread(target=stub.serve_forever,daemon=True);thread.start()
        try:
            with server(dict(env,AI_EVAL_JUDGE_AUTHORIZED='1',AI_EVAL_JUDGE_MODEL='synthetic-test',AI_EVAL_JUDGE_PORT=str(stub.server_port)),path) as c, ThreadPoolExecutor(1) as pool:
                c.timeout=70; a=API(c,project); endpoint=f'/tasks/{rid}/scores'; body=dict(metric_version_id=mid)
                pending=pool.submit(a.do,'POST',endpoint,body)
                try:
                    assert entered.wait(50), 'DeepEval bridge did not reach synthetic transport'
                    assert a.do('POST',endpoint,body)['status']=='judging'
                    a.post('/datasets',{'name':'write while judge waits'})
                    with closing(sqlite3.connect(path,timeout=.5)) as db: db.execute('BEGIN IMMEDIATE'); db.rollback()
                finally: release.set()
                ai=pending.result(); assert (ai['score'],ai['status'],ai['reason'])==(.8,'passed','synthetic SDK transport fixture')
                assert ai['duration_ms']>0 and ai['judge_config']['model']=='synthetic-test'
                assert a.do('POST',endpoint,body)==ai and len(a.do('GET','/tasks'))==1
                cr,turn,scores=result(a,rid); assert (turn['id'],turn['output'])==(before['id'],before['output']); assert cr['assessment']=='passed' and len(scores)==2
                assert len(seen)==1 and seen[0][0]=='/v1/chat/completions' and seen[0][1]['model']=='synthetic-test'
        finally: release.set();stub.shutdown();thread.join(3)


@pytest.mark.parametrize('outcome,status', [('timeout','judge_unknown'),('malformed','scoring_error')])
def test_provider_failure(monkeypatch,outcome,status):
    for k,v in [('AUTHORIZED','1'),('MODEL','synthetic'),('PORT','9999')]:monkeypatch.setenv('AI_EVAL_JUDGE_'+k,v)
    calls=[]
    def run(*args,**kwargs):
        calls.append(1)
        if outcome=='timeout':raise subprocess.TimeoutExpired('synthetic',60)
        return SimpleNamespace(stdout='{}')
    monkeypatch.setattr(providers.subprocess,'run',run); rule=Rule(kind='ai_geval',threshold=.7,value='criterion')
    val=providers.evaluate(rule,'q',SimpleNamespace(status='succeeded',turn_id=1,output='a'),None,providers.snapshot(rule))
    assert calls==[1] and (val['status'],val['score'])==(status,None) and val['error_code']
    assert aggregate([('failed',True),(status,False)])=='failed'
