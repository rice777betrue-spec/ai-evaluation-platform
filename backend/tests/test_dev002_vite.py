"""Exercise the independent Vite development server and loopback API proxy."""
import os
import shutil
import socket
import subprocess
import time
import httpx
from test_http import ROOT, migrated, server


def test_vite_proxy(migrated,tmp_path):
    with server(*migrated) as api, socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]; sock.close()
        env=dict(os.environ,AI_EVAL_API_PORT=str(api.base_url.port),NO_COLOR='1'); frontend=ROOT/'frontend'
        with (tmp_path/'vite.log').open('w') as out:
            proc=subprocess.Popen([shutil.which('node'),str(frontend/'node_modules/vite/bin/vite.js'),'--strictPort','--port',str(port)],cwd=frontend,env=env,stdout=out,stderr=out)
            try:
                with httpx.Client(base_url=f'http://127.0.0.1:{port}',trust_env=False) as c:
                    deadline=time.monotonic()+12
                    while time.monotonic()<deadline:
                        assert proc.poll() is None
                        try:
                            if c.get('/').status_code==200: break
                        except httpx.ConnectError: pass
                        time.sleep(.1)
                    assert '/src/main.tsx' in c.get('/').text
                    assert c.get('/api/v1/health').json()['data']['status']=='ok'
                    project = c.post('/api/v1/projects',json={'name':'Vite remembered access'}).json()['data']
                    remembered = c.post('/api/v1/browser-session/remember',json={},headers={
                        'Origin':str(c.base_url).rstrip('/'),'Authorization':'Bearer '+project['token']})
                    assert remembered.status_code == 200
                    assert c.get('/api/v1/projects/'+project['id']).status_code == 200
            finally:
                if proc.poll() is None: proc.terminate()
                proc.wait(timeout=10)
