"""Exercise the actual first-use UI; access the confirmation file as the local test operator only."""
import os
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from test_http import API,migrated,server


def test_first_use_model_form(migrated,tmp_path):
    env,path=migrated; seen=[]; ticket=tmp_path/'operator'/'confirmation.txt';grant=tmp_path/'approved.txt'
    class Stub(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            seen.append(self.path);self.send_response(404);self.end_headers()
        def do_POST(self):
            seen.append(self.path);self.send_response(200);self.end_headers();self.wfile.write(b'{"choices":[{"message":{"content":"OK"}}]}')
    with ThreadingHTTPServer(('127.0.0.1',0),Stub) as stub:
        th=Thread(target=stub.serve_forever,daemon=True);th.start();base=f'http://localhost:{stub.server_port}/team/v1'
        try:
            with server(dict(env,AI_EVAL_FIXED_PROBE='1',AI_EVAL_JUDGE_APPROVAL_FILE=str(grant),AI_EVAL_JUDGE_PAIR_FILE=str(ticket)),path) as c,sync_playwright() as pw:
                user=API(c);browser=pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER']);page=browser.new_page();page.goto(str(c.base_url).rstrip('/')+'/#projects');label=lambda n:page.get_by_label(n,exact=True);btn=lambda n:page.get_by_role('button',name=n,exact=True)
                label('已有项目令牌').fill(user.project['token']);btn('重新授权').click();expect(page.get_by_text('已授权',exact=True)).to_be_visible();btn('模型配置').click();label('API Key').fill('synthetic-fixture');label('API 请求地址').fill(base);btn('获取模型列表').click();expect(btn('生成本机确认码')).to_be_visible();assert not seen
                btn('生成本机确认码').click();expect(page.get_by_text(str(ticket),exact=True)).to_be_visible();label('本机确认码').fill(ticket.read_text(encoding='utf-8-sig').splitlines()[4]);btn('确认此地址').click();expect(page.get_by_text('地址已确认。',exact=False)).to_be_visible();assert not seen
                btn('获取模型列表').click();expect(page.get_by_text('服务不支持模型列表。',exact=False)).to_be_visible();label('默认模型').fill('team/demo');label('允许本项目用此模型评分').check();btn('保存模型配置').click();expect(page.get_by_text('配置版本 1',exact=True)).to_be_visible();assert user.do('GET','/judge-settings')['credential_required'];page.once('dialog',lambda dlg:dlg.accept());btn('试发一条消息').click();expect(page.get_by_text('模型已回复测试消息，未使用评测数据。')).to_be_visible();assert seen==['/team/v1/models','/team/v1/chat/completions'];browser.close()
        finally:stub.shutdown();th.join()


def test_custom_base_deepeval_real_transport(tmp_path):
    import json,subprocess,sys
    from pathlib import Path
    seen=[]
    class Stub(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.append((self.path,body['model'],self.headers.get('Authorization')))
            self.send_response(200);self.end_headers();self.wfile.write(b'{"choices":[{"message":{"content":"{\\"score\\":8,\\"reason\\":\\"synthetic only\\"}"}}]}')
    root=Path(__file__).resolve().parents[2]; runtime=root/'artifacts/judge-env'/('Scripts/python.exe' if sys.platform=='win32' else 'bin/python')
    with ThreadingHTTPServer(('127.0.0.1',0),Stub) as stub:
        th=Thread(target=stub.serve_forever,daemon=True);th.start();base=f'http://localhost:{stub.server_port}/tenant/api/v1';grant=tmp_path/'bases.txt';grant.write_text(base)
        try:
            run=subprocess.run([str(runtime),'scripts/judge_bridge.py'],cwd=root,env={**os.environ,'AI_EVAL_JUDGE_APPROVAL_FILE':str(grant),'AI_EVAL_JUDGE_ORIGINS':'','PYTHONUTF8':'1'},input=json.dumps(dict(endpoint=base,model='org/model:free',credential='synthetic',kind='GEval',criteria='Assess relevance.',input='question',output='answer')),text=True,capture_output=True,check=True,timeout=65)
            assert json.loads(run.stdout)['value']==.8 and seen==[('/tenant/api/v1/chat/completions','org/model:free','Bearer synthetic')]
        finally:stub.shutdown();th.join()
