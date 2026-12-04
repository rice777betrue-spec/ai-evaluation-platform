from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from threading import Thread
from time import monotonic,sleep
import json
from test_http import API,migrated,server

def wait(a,r):
    end=monotonic()+90
    while a.do('GET','/tasks/'+r+'/progress')['lifecycle']!='completed': assert monotonic()<end;sleep(.1)
    cr,=a.do('GET','/runs/'+r+'/case-results');return a.do('GET','/case-results/'+cr['id'])['turns']

def test_materials_on_wire(migrated):
    seen=[]
    class Stub(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers['Content-Length'])))['messages'][0]['content']); data=json.dumps({'choices':[{'message':{'content':json.dumps({'score':8,'reason':'synthetic fixture'})}}]}).encode();self.send_response(200);self.end_headers();self.wfile.write(data)
    env,path=migrated
    with ThreadingHTTPServer(('127.0.0.1',0),Stub) as stub:
        thread=Thread(target=stub.serve_forever,daemon=True);thread.start();url=f'http://127.0.0.1:{stub.server_port}'
        try:
            with server(dict(env,AI_EVAL_JUDGE_ORIGINS=url),path) as c:
                a=API(c);a.do('PUT','/judge-settings',dict(endpoint=url,model='synthetic',authorized=True,allow_history=True,allow_evidence=True)); t=a.post('/targets',dict(name='fixture',adapter='mock.business'));d=a.post('/datasets',{'name':'tests'});v=a.post('/datasets/'+d['id']+'/versions',{'cases':[dict(name='multi',turns=['prior-MARK','current-MARK'],references=[None,'gold-MARK'])]}); metric=a.post('/metrics',dict(name='rubric',rule=dict(kind='ai_geval',value='match reference',threshold=.5,materials=['reference','history','evidence'])));r=a.do('POST','/tasks',dict(target_id=t['id'],client_key='one',dataset_version_id=v['id'],metric_version_ids=[metric['id']]),202);first,second=wait(a,r['id']);assert first['scores'][0]['status']=='insufficient_evidence';assert second['scores'][0]['status']=='passed',second['scores'];assert len(seen)==1 and all(value in seen[0] for value in ('prior-MARK','current-MARK','gold-MARK','history','evidence','route'))
        finally:stub.shutdown();thread.join()

def test_history_frozen_for_rescore_and_isolated(migrated):
    import sqlite3
    env,path=migrated
    with server(dict(env,AI_EVAL_JUDGE_ORIGINS='http://127.0.0.1:9111'),path) as c:
        a=API(c);a.do('PUT','/judge-settings',dict(endpoint='http://127.0.0.1:9111',model='synthetic',authorized=False,allow_history=True)); target=a.post('/targets',dict(name='mock',adapter='mock.llm'))['id'];
        def run(text,prev=None):
            r=a.do('POST','/tasks',dict(client_key=text,target_id=target,input=text,previous_run_id=prev),202);return r['id'],wait(a,r['id'])[0]
        root,_=run('my-prior');other,_=run('other-session');rid,t=run('new-turn',root);mid=a.post('/metrics',dict(name='history',rule=dict(kind='ai_geval',threshold=.5,value='context',materials=['history'])))['id'];
        with sqlite3.connect(path) as db:
            frozen=json.loads(db.execute('select material_snapshot from turn_results where id=?',(t['id'],)).fetchone()[0]);assert [x['input'] for x in frozen['history']]==['my-prior']; db.execute("update runs set snapshot=json_set(snapshot,'$.request.input','later-change') where id=?",(root,));db.commit()
        assert a.do('POST',f'/tasks/{rid}/scores',{'metric_version_id':mid})['status']=='unscored';assert a.do('POST',f'/tasks/{other}/scores',{'metric_version_id':mid})['status']=='insufficient_evidence';assert len(a.do('GET','/tasks'))==3
        API(c).do('POST',f'/tasks/{rid}/scores',{'metric_version_id':mid},404)
