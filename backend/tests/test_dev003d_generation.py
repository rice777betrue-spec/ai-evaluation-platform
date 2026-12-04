import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from test_http import API, migrated, server


def test_generate_only_reviewable_candidates(migrated):
    env,path=migrated
    with server(env,path) as c:p=API(c).project
    seen=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))));self.send_response(200);self.end_headers()
            item={'name':'协议样本','turns':['合成输入']};self.wfile.write(json.dumps({'choices':[{'message':{'content':json.dumps({'cases':[item,item]})}}]}).encode())
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as stub:
        thread=Thread(target=stub.serve_forever,daemon=True);thread.start()
        try:
            with server(dict(env,AI_EVAL_GENERATOR_PROJECT=p['id'],AI_EVAL_GENERATOR_MODEL='synthetic',AI_EVAL_GENERATOR_PORT=str(stub.server_port)),path) as c:
                a=API(c,p);req={'category':'模型能力','count':2};api='/dataset-candidates';API(c).do('POST',api,req,409);assert not seen
                res=a.do('POST',api,req);assert len(res['cases'])==len(seen)==1 and a.do('GET','/datasets')==[];assert p['token'] not in str(seen)
                a.do('POST',api,dict(req,count=11),422);assert len(seen)==1
        finally:stub.shutdown();thread.join()
