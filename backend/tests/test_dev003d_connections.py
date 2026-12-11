import json, os
from threading import Thread
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from playwright.sync_api import sync_playwright,expect
from test_http import API,migrated,server
from test_dev003c_experiments import ready,fixture_pair


def test_judge_ui_requires_permission_and_tests_model(migrated):
    seen=[];env,path=migrated
    class Stub(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            seen.append(self.path);self.send_response(200);self.end_headers();self.wfile.write(b'{"data":[{"id":"fixture"}]}')
    with ThreadingHTTPServer(('127.0.0.1',0),Stub) as stub:
        th=Thread(target=stub.serve_forever,daemon=True);th.start();origin=f'http://127.0.0.1:{stub.server_port}'
        try:
            with server(dict(env,AI_EVAL_JUDGE_ORIGINS=origin),path) as c,sync_playwright() as pw:
                a=API(c);p=pw.chromium.launch(executable_path=os.getenv('AI_EVAL_BROWSER')).new_page();p.goto(str(c.base_url).rstrip('/')+'/#projects');f=lambda s:p.get_by_label(s,exact=True);b=lambda s:p.get_by_role('button',name=s,exact=True)
                f('已有项目令牌').fill(a.project['token']);b('重新授权').click();expect(p.get_by_text('已授权',exact=True)).to_be_visible();b('模型配置').click();f('API 请求地址').fill(origin);f('默认模型').fill('fixture');b('保存模型配置').click();expect(p.get_by_text('配置版本 1')).to_be_visible();expect(b('测试连接')).to_be_disabled();assert not seen
                f('允许本项目用此模型评分').check();b('保存模型配置').click();expect(b('测试连接')).to_be_enabled();b('测试连接').click();expect(p.get_by_text('已验证服务与模型')).to_be_visible();assert seen==['/v1/models']
                f('允许本项目用此模型评分').uncheck();b('保存模型配置').click();expect(p.get_by_text('配置版本 3',exact=True)).to_be_visible();expect(b('测试连接')).to_be_disabled();assert not a.do('GET','/judge-settings')['authorized']
        finally:stub.shutdown();th.join()


def test_trace_filters_scope_and_date(migrated):
    with server(*migrated) as c:
        a=API(c);l,r=ready(a,fixture_pair(a));q='/trace-search?experiment='+l['id'];records=a.do('GET',q);assert records and {t['run_id'] for t in records}=={l['run_id']};API(c).do('GET',q,expect=404);assert not a.do('GET',q+'&day=2000-01-01') and not a.do('GET',q+'&version=absent');assert a.do('GET',q+'&day='+records[0]['created_at'][:10])==records
