"""Upgrade a populated 0001 DB; compare old column values, then traverse history over HTTP."""
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import closing
from test_http import ROOT, API, command, server


def test_populated_0001_upgrade(tmp_path):
    path=tmp_path/'history.sqlite'; env=dict(os.environ,AI_EVAL_DB=str(path),PYTHONPATH=str(ROOT/'backend'),PYTHONUTF8='1')
    command(env,'alembic','upgrade','0001'); token=secrets.token_urlsafe(32)
    request=dict(target_id='t',case_id='c',metric_version_ids=['mv'],config={},timeout_ms=2000,require_trace=True)
    snap={'implementation_version':'DEV-001.1','dataset_version_id':'v','case':{'id':'c','turns':['example']},'request':request}
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        def insert(table,**fields):
            if table!='projects': fields['project_id']='p'
            db.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",list(fields.values()))
        insert('projects',id='p',name='legacy',archived=0,token_hash=hashlib.sha256(token.encode()).hexdigest()); insert('targets',id='t',name='demo',adapter='mock.llm')
        insert('datasets',id='d',name='demo'); insert('dataset_versions',id='v',dataset_id='d',number=1); insert('test_cases',id='c',version_id='v',name='demo',turns='["example"]')
        insert('metrics',id='m',name='demo');insert('metric_versions',id='mv',metric_id='m',number=1,rule='{"kind":"contains","value":"example","critical":false}')
        insert('runs',id='r',created_at='2026-12-01T00:00:00+00:00',target_id='t',execution='succeeded',assessment='passed',source='mock',snapshot=json.dumps(snap))
        insert('case_results',id='cr',case_id='c',run_id='r',execution='succeeded',assessment='passed'); insert('turn_results',id='turn',case_result_id='cr',turn_id=1,execution='succeeded',output='example',source='mock',extensions='{}',evidence='observed')
        insert('metric_results',id='s',turn_result_id='turn',metric_version_id='mv',status='passed',reason='matched'); insert('traces',id='tr',turn_result_id='turn',adapter_trace_id='atr',source='mock',run_id='r',case_id='c',turn_id=1)
        insert('spans',id='node',trace_id='tr',span_id='n',name='model',span_type='llm',state='completed',evidence='observed',detail='{}'); db.commit()
        before={}
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name!='alembic_version'"):
            cur=db.execute(f'SELECT * FROM {table}');before[table]=(','.join(x[0] for x in cur.description),cur.fetchall())
    assert len(before)==13
    command(env,'alembic','upgrade','head')
    with closing(sqlite3.connect(path)) as db:
        for table,(cols,original) in before.items(): assert db.execute(f'SELECT {cols} FROM {table}').fetchall()==original
        assert db.execute('PRAGMA foreign_key_check').fetchall()==[]; assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0012',)
    with server(env,path) as c:
        a=API(c,{'id':'p','token':token});assert a.do('GET','/runs/r')['snapshot']==snap
        turn=a.do('GET','/case-results/cr')['turns'][0];assert (turn['output'],turn['scores'][0]['status'],turn['trace']['id'])==('example','passed','tr')
        assert a.do('GET','/traces/tr')['case_id']=='c'; assert a.do('GET','/traces/tr/spans')[0]['duration_ms'] is None


