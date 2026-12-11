"""Provider setup: no external network or real key used."""
import json
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from playwright.sync_api import sync_playwright, expect
from app.evaluation import transport as t
from app.api import authoring as api
from test_http import API, migrated, server


def test_paths_and_exact_lan_grant(monkeypatch):
    base='http://192.168.100.100:19080'
    monkeypatch.setenv('AI_EVAL_JUDGE_ORIGINS', t.ZHIPU_ORIGIN)
    monkeypatch.delenv('AI_EVAL_JUDGE_LAN_ORIGINS',raising=False)
    assert t.api_path(t.ZHIPU_BASE+'/', 'chat/completions')=='/api/paas/v4/chat/completions'
    assert t.origin(t.ZHIPU_BASE)[1]==443
    with pytest.raises(ValueError): t.resolve(base+'/v1')
    monkeypatch.setenv('AI_EVAL_JUDGE_LAN_ORIGINS',base)
    assert t.resolve(base+'/v1/')[1:]==(19080,'192.168.100.100')
    assert t.api_path(base+'/v1','models')=='/v1/models'
    for bad in (base+'1',base+'/v1/extra',base+'?key=x',base.replace('100:','101:'),base.replace('192.168.100.100','169.254.169.254'),t.ZHIPU_ORIGIN+'/api/coding/paas/v4'):
        with pytest.raises(ValueError): t.resolve(bad)


def test_official_transport_contract(monkeypatch):
    calls=[]
    class Conn:
        def request(self,*args,**kwargs): calls.append((args,kwargs))
        def getresponse(self): return SimpleNamespace(status=200,read=lambda _n:b'{"data":[{"id":"demo-model"}],"choices":[{"message":{"content":"OK"}}]}')
        def close(self): pass
    monkeypatch.setenv('AI_EVAL_JUDGE_ORIGINS',t.ZHIPU_ORIGIN)
    monkeypatch.setattr(api,'connection',lambda _url: Conn())
    assert api.model_ids(t.ZHIPU_BASE,'test-marker')==['demo-model']
    assert calls[0][0]==('GET','/api/paas/v4/models')
    db=SimpleNamespace(rollback=lambda:None);p=SimpleNamespace(id='fixture')
    monkeypatch.setattr(api.js,'settings',lambda *_:{'authorized':True,'endpoint':t.ZHIPU_BASE,'model':'demo-model','revision':'synthetic'})
    monkeypatch.setattr(api.js,'current',lambda _:True)
    monkeypatch.setenv('AI_EVAL_ZHIPU_FIXED_PROBE','0')
    with pytest.raises(HTTPException): api.fixed_probe(p,db)
    assert len(calls)==1
    monkeypatch.setenv('AI_EVAL_ZHIPU_FIXED_PROBE','1'); api.fixed_probe(p,db)
    method,path,body,_=calls[-1][0];assert (method,path)==('POST','/api/paas/v4/chat/completions')
    assert json.loads(body)['messages']==[{'role':'user','content':'Reply only with OK.'}]


def test_discover_and_select_in_browser(migrated):
    env,path=migrated; calls=[]; key='synthetic-key-only'
    class Stub(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((self.path,self.headers.get('Authorization')));self.send_response(200);self.end_headers();self.wfile.write(b'{"data":[{"id":"fixture-one"},{"id":"fixture-two"}]}')
        def log_message(self,*_): pass
    with ThreadingHTTPServer(('127.0.0.1',0),Stub) as stub:
        thread=Thread(target=stub.serve_forever,daemon=True);thread.start();origin=f'http://127.0.0.1:{stub.server_port}'
        try:
            with server(dict(env,AI_EVAL_JUDGE_ORIGINS=origin+'/api/v1'),path) as c,sync_playwright() as pw:
                user=API(c);browser=pw.chromium.launch(executable_path=os.environ.get('AI_EVAL_BROWSER'));page=browser.new_page(viewport={'width':1360,'height':1000});page.goto(str(c.base_url).rstrip('/')+'/#projects');f=lambda n:page.get_by_label(n,exact=True);btn=lambda n:page.get_by_role('button',name=n,exact=True)
                f('已有项目令牌').fill(user.project['token']);btn('重新授权').click();expect(page.get_by_text('已授权',exact=True)).to_be_visible();expect(f('API Key')).to_have_count(0);btn('模型配置').click()
                expect(page).to_have_url(str(c.base_url).rstrip('/')+'/#judge-models');expect(page.get_by_role('heading',name='模型配置',level=1)).to_be_visible();expect(f('已有项目令牌')).to_have_count(0)
                page.go_back();expect(page.get_by_role('heading',name='项目管理',level=1)).to_be_visible();page.go_forward();expect(btn('模型配置')).to_have_attribute('aria-current','page')
                expect(page.get_by_role('region',name='模型列表')).to_be_visible();expect(page.get_by_text('还没有模型。',exact=False)).to_be_visible()
                f('API 请求地址').fill(origin+'/old');f('API Key').fill(key);f('API 请求地址').fill(origin+'/api/v1');expect(f('API Key')).to_have_value('');f('API Key').fill(key);btn('获取模型列表').click();f('可用模型').select_option('fixture-two');expect(f('默认模型')).to_have_value('fixture-two');assert user.do('GET','/judge-settings')=={}
                btn('＋ 手动添加').click();f('实际请求模型').fill('org/model:free');f('显示名称（选填）').fill('备用模型');btn('添加到列表').click();f('使用 fixture-two').check();f('允许本项目用此模型评分').check();btn('保存模型配置').click();expect(page.get_by_text('配置版本 1',exact=True)).to_be_visible();btn('测试连接').click();expect(page.get_by_text('已验证服务与模型')).to_be_visible();assert calls==[('/api/v1/models','Bearer '+key)]*2
                cfg=user.do('GET','/judge-settings');assert key not in str(cfg) and cfg['models']==[{'id':'fixture-two','label':''},{'id':'org/model:free','label':'备用模型'}]
                shots=Path('artifacts/qa');shots.mkdir(parents=True,exist_ok=True);page.locator('section').filter(has=page.get_by_role('heading',name='评分模型连接')).screenshot(path=str(shots/'judge-setup.png'))
                f('使用 org/model:free').check();btn('保存模型配置').click();expect(page.get_by_text('配置版本 2',exact=True)).to_be_visible();cfg=user.do('GET','/judge-settings');assert cfg['model']=='org/model:free' and cfg['credential_required'];assert API(c).do('GET','/judge-settings')=={};browser.close()
        finally:stub.shutdown();thread.join()
    assert key.encode() not in path.read_bytes()


@pytest.mark.parametrize('prefix',['/api/paas/v4','/api/v1','/team/compatible/v1'])
def test_sdk_scoring_on_loopback_only(prefix):
    """The actual isolated SDK sends a completion to a synthetic local server, never to Zhipu."""
    import subprocess, sys
    root=Path(__file__).resolve().parents[2]; seen=[]
    class Stub(BaseHTTPRequestHandler):
        def log_message(self,*_): pass
        def do_POST(self):
            seen.append((self.path,json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(200);self.end_headers();self.wfile.write(b'{"choices":[{"message":{"content":"{\\"score\\":8,\\"reason\\":\\"synthetic\\"}"}}]}')
    with ThreadingHTTPServer(('127.0.0.1',0),Stub) as stub:
        thread=Thread(target=stub.serve_forever,daemon=True);thread.start()
        try:
            script="""import sys,runpy,json
from urllib.parse import urlsplit
sys.path.insert(0,'backend');from app.evaluation import transport as t
port=int(sys.argv[1]);t.resolve=lambda _: (urlsplit('http://127.0.0.1'),port,'127.0.0.1')
main=runpy.run_path('scripts/judge_bridge.py')['main']
r=main(dict(endpoint='https://gateway.example'+sys.argv[2],model='synthetic',kind='GEval',criteria='Assess relevance.',input='q',output='a'));assert r['value']==0.8 and r['reason']=='synthetic'
"""
            exe=root/'artifacts/judge-env'/('Scripts/python.exe' if sys.platform=='win32' else 'bin/python');subprocess.run([str(exe),'-c',script,str(stub.server_port),prefix],cwd=root,check=True,timeout=65)
            (path,request),=seen;assert path==prefix+'/chat/completions' and request['model']=='synthetic' and 'response_format' not in request
        finally:stub.shutdown();thread.join()


def test_exact_hot_approval(tmp_path,monkeypatch):
    f=tmp_path/'approved.txt';monkeypatch.setenv('AI_EVAL_JUDGE_APPROVAL_FILE',str(f));monkeypatch.setenv('AI_EVAL_JUDGE_ORIGINS','')
    base='https://gateway.example/team/compatible/v1'; local='http://localhost:11434/v1'
    with pytest.raises(ValueError): t.origin(base)
    f.write_text(base+'\n'+local,encoding='utf-8-sig');assert t.origin(base+'/')[1]==443 and t.resolve(local)[2]=='127.0.0.1'
    assert t.api_path(base+'/chat/completions','models')=='/team/compatible/v1/models'
    for other in ('/evil','/../v1','/%2F','?key=fake','#','\\a'):
        with pytest.raises(ValueError): t.origin(base+other)
    f.write_text('');
    with pytest.raises(ValueError): t.origin(base)


@pytest.mark.parametrize('status,raw,msg',[(401,b'','拒绝'),(403,b'','拒绝'),(404,b'','手动'),(200,b'<html>','目录')])
def test_discovery_failure(monkeypatch,status,raw,msg):
    base='https://openrouter.ai/api/v1';monkeypatch.setenv('AI_EVAL_JUDGE_ORIGINS',base)
    conn=SimpleNamespace(request=lambda *a,**k:None,getresponse=lambda:SimpleNamespace(status=status,read=lambda _:raw),close=lambda:None)
    monkeypatch.setattr(api,'connection',lambda _:conn)
    with pytest.raises(HTTPException) as err: api.model_ids(base,None)
    assert msg in err.value.detail


def test_operator_confirmation_and_real_chat_protocol(migrated,tmp_path):
    env,path=migrated;seen=[]; ticket=tmp_path/'private'/'confirmation.txt'; grants=tmp_path/'approved.txt'
    class Stub(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path,json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(200);self.end_headers();self.wfile.write(b'{"choices":[{"message":{"content":"OK"}}]}')
        def log_message(self,*_):pass
    with ThreadingHTTPServer(('127.0.0.1',0),Stub) as stub:
        th=Thread(target=stub.serve_forever,daemon=True);th.start();base=f'http://localhost:{stub.server_port}/gateway/v1'; body={'endpoint':base};settings={**body,'authorized':True,'model':'org/model:free'}
        try:
            with server(dict(env,AI_EVAL_FIXED_PROBE='1',AI_EVAL_JUDGE_APPROVAL_FILE=str(grants),AI_EVAL_JUDGE_PAIR_FILE=str(ticket)),path) as c:
                a,b=API(c),API(c);a.do('PUT','/judge-settings',settings,422);req=a.do('POST','/judge-settings/address-request',body);code=ticket.read_text(encoding='utf-8-sig').splitlines()[4];assert code not in str(req);proof={**body,'code':code};b.do('POST','/judge-settings/address-confirm',proof,409);a.do('POST','/judge-settings/address-confirm',{**proof,'endpoint':base+'/other'},409);a.do('POST','/judge-settings/address-confirm',{**proof,'code':'0'*12},403);a.do('POST','/judge-settings/address-confirm',proof);a.do('POST','/judge-settings/address-confirm',proof,409);assert not ticket.exists() and not seen
                a.do('PUT','/judge-settings',settings);a.do('POST','/judge-settings/fixed-probe',{});assert len(seen)==1 and seen[0][0]=='/gateway/v1/chat/completions' and seen[0][1]['messages']==[{'role':'user','content':'Reply only with OK.'}];a.do('PUT','/judge-settings',{**settings,'endpoint':base+'/other'},422)
        finally:stub.shutdown();th.join()
