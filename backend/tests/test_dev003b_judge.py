import json,socket,pytest
from app.evaluation.transport import origin,resolve
from test_http import API,migrated,server

def test_approved_origins(monkeypatch):
    monkeypatch.setenv('AI_EVAL_JUDGE_ORIGINS','https://judge.example,http://127.0.0.1:9111'); monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(0,0,0,'',('127.0.0.2',443))]);
    with pytest.raises(ValueError):resolve('https://judge.example')
    for value in ('https://judge.example/path','http://127.0.0.1:9112','https://user@judge.example'): 
        with pytest.raises(ValueError):origin(value)

def test_project_config(migrated):
    env,path=migrated; url='http://127.0.0.1:9111'; secret='synthetic-secret-marker'
    with server(dict(env,AI_EVAL_JUDGE_ORIGINS=url),path) as c:
        a=API(c); settings=dict(endpoint=url,model='fixture',authorized=False,credential=secret); a.do('PUT','/judge-settings',{**settings,'endpoint':'http://localhost'},422); cfg=a.do('PUT','/judge-settings',settings); assert cfg['number']==1 and secret not in json.dumps(cfg) and a.do('GET','/judge-settings')==cfg; a.do('POST','/judge-settings/check',{},409); assert API(c).do('GET','/judge-settings')=={}
    assert secret.encode() not in path.read_bytes()

def test_check_no_redirect_and_revocation(migrated):
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from threading import Thread
    calls=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            calls.append(self.path);self.send_response(302);self.send_header('Location','/not-approved');self.end_headers()
    env,path=migrated
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as stub:
        thread=Thread(target=stub.serve_forever,daemon=True);thread.start();url=f'http://127.0.0.1:{stub.server_port}'
        try:
            with server(dict(env,AI_EVAL_JUDGE_ORIGINS=url),path) as c:
                a=API(c);cfg=dict(endpoint=url,model='stub',authorized=True);a.do('PUT','/judge-settings',cfg);a.do('POST','/judge-settings/check',{},422);a.do('PUT','/judge-settings',{**cfg,'authorized':False});a.do('POST','/judge-settings/check',{},409);assert calls==['/v1/models']
        finally:stub.shutdown();thread.join()
