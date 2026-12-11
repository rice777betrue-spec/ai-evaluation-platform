"""UX-002: disposable databases and loopback only; never the daily instance/device."""
import base64,io,json,time
from uuid import uuid4
import pytest
from test_http import migrated,server,API
from test_resident_connections import complete,connect
from resident_fixture import resident_wire,certs
from app.services.case_import import parse,mapped
from app.services.analytics import latency


def submit(a,target,text,mode='single',previous=None,metrics=None):
    body=dict(client_key=uuid4().hex,target_id=target,input=text,session_mode=mode,metric_version_ids=metrics or [])
    if previous: body['previous_run_id']=previous
    return a.do('POST','/tasks',body,202)


def test_single_multi_boundaries_and_manual_failure(migrated):
    with server(*migrated) as client:
        a=API(client); target=a.post('/targets',{'name':'模拟模型','adapter':'mock.llm'})['id']
        first=submit(a,target,'FIRST'); x=complete(a,first['id'])
        second=submit(a,target,'SECOND'); y=complete(a,second['id'])
        assert x['snapshot']['conversation']!=y['snapshot']['conversation']
        assert y['snapshot']['history']==['SECOND'] and 'FIRST' not in y['cases'][0]['turns'][0]['output']
        assert a.do('GET',f"/tasks/{second['id']}/conversation")['state']=='single_complete'
        a.do('POST','/tasks',dict(client_key=uuid4().hex,target_id=target,input='bad',session_mode='multi',previous_run_id=first['id']),409)
        r=submit(a,target,'remember','multi');complete(a,r['id'])
        assert a.do('GET',f"/tasks/{r['id']}/conversation")['can_continue']
        r2=submit(a,target,'follow','multi',r['id']); report=complete(a,r2['id'])
        assert report['snapshot']['history']==['remember','follow']
        result=report['cases'][0]; turn=result['turns'][0]
        a.do('POST','/failures',dict(result_id=result['id']),409)
        f=a.post('/failures',dict(result_id=result['id'],source='manual',reason='用户认为答非所问'))
        assert f['source']=='manual'
        detail=a.do('GET','/failures/'+f['id'])
        assert detail['original']['case']['plan']['turns']==['remember','follow']
        assert len(detail['original']['context'])==2
        assert detail['original']['case']['plan']['references']==[None,None]
        assert a.do('GET','/reports/tasks/'+r2['id'])['cases'][0]['assessment']==result['assessment']
        trace=a.do('GET','/trace-turns/'+turn['id']); assert trace['case_result_id']==result['id'] and 'target' in trace
        foreign=API(client);foreign.do('GET','/trace-turns/'+turn['id'],expect=404)
        a.do('POST',f"/tasks/{r2['id']}/conversation/close",{})
        for _ in range(100):
            state=a.do('GET',f"/tasks/{r2['id']}/conversation")
            if not state['can_continue'] and state['state']!='closing': break
            time.sleep(.03)
        assert state['state']=='expired_or_closed'
        a.do('POST','/tasks',dict(client_key=uuid4().hex,target_id=target,input='no replay',session_mode='multi',previous_run_id=r2['id']),409)


def test_real_protocol_single_close_and_no_replay(migrated,resident_wire,certs):
    with server(*migrated) as client:
        a=API(client); row=connect(a,resident_wire,certs)
        a.do('POST',f"/connections/{row['id']}/verify",{})
        reports=[]
        for text in ('one independent input','another independent input'):
            r=submit(a,row['target_id'],text); reports.append(complete(a,r['id']))
        assert len(resident_wire.posted)==2
        ids=[r['cases'][0]['turns'][0]['extensions']['xiyue']['session_id'] for r in reports]
        assert ids[0]!=ids[1]
        assert not resident_wire.sessions
        assert sorted(x['operation'] for x in resident_wire.controls.values())==['close','close','create','create']
        for report in reports:
            t=report['cases'][0]['turns'][0]
            d=a.do('GET','/trace-turns/'+t['id'])
            assert d['extensions']['xiyue']['manifest_id'] and d['source']=='real'


@pytest.mark.parametrize('suffix,raw',[
    ('.csv','名称,问题,参考答案\n一,你好,好\n'),
    ('.json',json.dumps([{'name':'一','turns':['你好','追问'],'references':[None,'答案']}],ensure_ascii=False)),
    ('.jsonl',json.dumps({'问题':'你好','标签':'a,b','入口类型':'model'},ensure_ascii=False)),
    ('.json',json.dumps({'format':'eval-cases-v1','cases':[{'name':'保留配置','turns':['a'],'spec':{'entry':'model','tags':['z']}}]})),
])
def test_import_text_formats(suffix,raw):
    d=parse('cases'+suffix,base64.b64encode(raw.encode()).decode()); value=mapped(d['rows'],d['mapping'])
    assert not value['errors'] and len(value['cases'])==1


def test_xlsx_limits_formulas_and_errors():
    from openpyxl import Workbook
    w=Workbook(); ws=w.active;ws.append(['名称','问题','参考答案']);ws.append(['多轮','["a","b"]','[null,"c"]'])
    b=io.BytesIO();w.save(b);d=parse('data.xlsx',base64.b64encode(b.getvalue()).decode())
    assert mapped(d['rows'],d['mapping'])['cases'][0]['case']['turns']==['a','b']
    ws['B2']='=1+1'; b=io.BytesIO();w.save(b)
    with pytest.raises(ValueError,match='第 2 行包含公式'): parse('x.xlsx',base64.b64encode(b.getvalue()).decode())
    rows=[{'q':'a','_row':2},{'q':'a','_row':3},{'q':'','_row':4}]
    d=mapped(rows,{'turns':'q'});assert d['duplicates']==[{'row':3,'duplicate_of':2}] and d['errors'][0]['row']==4
    with pytest.raises(ValueError):parse('x.json',base64.b64encode(b' '* (4*1024*1024+1)).decode())


def test_confirm_import_versions_cas_and_regression(migrated):
    with server(*migrated) as client:
        a=API(client)
        body=dict(client_key='import1',mode='new',name='回归数据',dataset_id=None,base_number=0,duplicate_policy='skip',cases=[{'name':'一','turns':['q']},{'name':'重复','turns':['q']}])
        v=a.post('/dataset-import/confirm',body);assert v['count']==1 and v['skipped']==1
        assert a.post('/dataset-import/confirm',body)['id']==v['id']
        a.do('POST','/dataset-import/confirm',{**body,'cases':[{'name':'不同','turns':['changed']}]},409)
        old=a.do('GET',f"/dataset-versions/{v['id']}/cases")
        v2=a.post('/dataset-import/confirm',dict(body,client_key='import2',mode='append',dataset_id=v['dataset_id'],name=None,base_number=1,cases=[{'name':'二','turns':['second']}]))
        assert v2['number']==2 and v2['count']==2
        a.do('POST','/dataset-import/confirm',dict(body,client_key='stale',mode='replace',dataset_id=v['dataset_id'],base_number=1),409)
        assert a.do('GET',f"/dataset-versions/{v['id']}/cases")==old
        b=API(client);b.do('POST','/dataset-import/confirm',dict(body,mode='append',dataset_id=v['dataset_id'],base_number=2),404)
        target=a.post('/targets',{'name':'模拟','adapter':'mock.llm'})['id'];r=submit(a,target,'wrong');report=complete(a,r['id'])
        f=a.post('/failures',dict(result_id=report['cases'][0]['id'],source='manual',reason='需要正确期望'))
        metric=a.post('/metrics',{'name':'正确期望','rule':{'kind':'contains','value':'correct'}})['id']
        a.do('PUT',f"/failures/{f['id']}/regression-plan",dict(name='复现',turns=['wrong'],references=['correct'],spec={'metric_version_ids':[metric],'tags':['regression']}))
        pub=a.post(f"/failures/{f['id']}/publish",dict(dataset_id=v['dataset_id'],base_number=2))
        rows=a.do('GET',f"/dataset-versions/{pub['version_id']}/cases")
        assert next(c for c in rows if c['id']==pub['case_id'])['references']==['correct']
        assert a.do('GET','/regression-datasets')==[v['dataset_id']]
        assert a.do('GET',f"/dataset-versions/{v['id']}/cases")==old


def test_overview_scope_empty_and_comparison_missing(migrated):
    with server(*migrated) as client:
        a=API(client);empty=a.do('GET','/overview')['dashboard']
        assert empty['quality']['pass_rate'] is None and empty['mean_response_ms'] is None and not empty['trend']
        t=a.post('/targets',{'name':'模拟对象','adapter':'mock.llm'})['id'];r=submit(a,t,'synthetic');complete(a,r['id'])
        d=a.do('GET','/overview?scope=mock')['dashboard']; assert d['response_samples']==1 and d['quality']['pass_rate'] is None
        assert a.do('GET','/overview?scope=xiyue.model')['dashboard']['response_samples']==0
        b=API(client); b.do('GET','/overview?target_id='+t,expect=404)
    result=latency([{'turns':[{'execution':'succeeded','duration_ms':None,'trace':{'spans':[{'name':'tts','duration_ms':None}]}}]}])
    assert result=={'response':{'mean_ms':None,'samples':0},'modules':{}}


def test_cleanup_fault_does_not_kill_dispatcher():
    from app.workers.serial import Worker
    from time import monotonic
    class Bad:
        def close(self):raise RuntimeError('offline cleanup fault')
    w=Worker();w.sessions[('p','t','s')]=(Bad(),None,None,monotonic()-901)
    w.expire();assert not w.sessions


def test_real_session_expiry_blocks_continuation_without_replay(migrated,resident_wire,certs):
    import sqlite3
    from app.adapters.xiyue.ledger import ledger_path
    with server(*migrated) as client:
        a=API(client); row=connect(a,resident_wire,certs)
        a.do('POST',f"/connections/{row['id']}/verify",{})
        first=submit(a,row['target_id'],'fixture first','multi');complete(a,first['id'])
        with sqlite3.connect(ledger_path(migrated[1])) as db:
            db.execute('UPDATE sessions SET expires=0')
        before=len(resident_wire.calls)
        state=a.do('GET',f"/tasks/{first['id']}/conversation")
        assert not state['can_continue'] and state['state']=='expired_or_unavailable'
        assert len(resident_wire.calls)==before
        a.do('POST','/tasks',dict(client_key=uuid4().hex,target_id=row['target_id'],input='must not dispatch',session_mode='multi',previous_run_id=first['id']),409)
        assert len(resident_wire.posted)==1
        a.do('POST',f"/tasks/{first['id']}/conversation/close",{})
        for _ in range(100):
            if not resident_wire.sessions: break
            time.sleep(.03)
        assert not resident_wire.sessions


def test_business_standby_is_not_silent_reply_or_replay(migrated,resident_wire,certs):
    from copy import deepcopy
    from resident_fixture import MSG
    from app.adapters.xiyue import protocol_v2 as wire
    def standby(method,path,response):
        code,value=response
        if isinstance(value,dict) and value.get('kind') in ('result','trace'):
            kind=value['kind']; replacement=deepcopy(MSG['standby-'+kind])
            replacement.update({k:value[k] for k in wire.CORRELATION})
            replacement['trace_id']=value['trace_id']
            if kind=='result':
                for k in ('effective_parameters','effective_config_sha256'):
                    replacement[k]=value[k]
            return code,replacement
        return response
    resident_wire.filter=standby
    with server(*migrated) as client:
        a=API(client);row=connect(a,resident_wire,certs,'business')
        a.do('POST',f"/connections/{row['id']}/verify",{})
        first=submit(a,row['target_id'],'fixture standby','multi');report=complete(a,first['id'])
        turn=report['cases'][0]['turns'][0]
        assert turn['execution']=='succeeded',turn
        assert turn['output']=='' and turn['extensions']['xiyue']['speech']['reason']=='standby'
        state=a.do('GET',f"/tasks/{first['id']}/conversation")
        assert state['state']=='standby' and not state['can_continue']
        a.do('POST','/tasks',dict(client_key=uuid4().hex,target_id=row['target_id'],input='not sent',session_mode='multi',previous_run_id=first['id']),409)
        assert len(resident_wire.posted)==1 and not resident_wire.sessions


def test_import_templates_and_resource_limits(migrated):
    with server(*migrated) as client:
        a=API(client)
        for fmt in ('csv','json','jsonl'):
            response=client.get(a.base+'/dataset-import/template/'+fmt,headers=a.headers)
            assert response.status_code==200
            parsed=parse('template.'+fmt,base64.b64encode(response.content).decode())
            result=mapped(parsed['rows'],parsed['mapping'])
            assert not result['errors'] and result['cases'][0]['case']['references']==[None,None]
        a.do('POST','/dataset-import/map',dict(rows=[{'q':'test'}]*501,mapping={'turns':'q'}),422)
        a.do('POST','/dataset-import/preview',dict(filename='bad.json',content=base64.b64encode(b'not-json').decode()),422)
        assert a.do('GET','/datasets')==[]
