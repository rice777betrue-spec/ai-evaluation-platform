"""UX-002 isolated regression runner. No daily DB, credential configuration or device."""
import hashlib,json,os,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'evidence'
OUT.mkdir(exist_ok=True)
label=os.environ.get('UX002_RUN_LABEL','ux002-final')
if not label.replace('-','').isalnum(): raise SystemExit('Use an alphanumeric run label')
browser=os.environ.get('UX002_BROWSER',r'C:\Program Files\Google\Chrome\Application\chrome.exe')
if not Path(browser).is_file(): raise SystemExit('Set UX002_BROWSER to installed Chromium; no download is attempted')
with tempfile.TemporaryDirectory(prefix='ux002-offline-') as temp:
    env={k:v for k,v in os.environ.items() if not k.startswith('AI_EVAL_') and k not in ('OPENAI_API_KEY','ANTHROPIC_API_KEY')}
    env.update(PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',CERT_OFFLINE_LOOPBACK_ONLY='1',
        AI_EVAL_DB=str(Path(temp)/'isolated.sqlite'),AI_EVAL_BROWSER=browser,
        PYTHONPATH=os.pathsep.join(str(ROOT/x) for x in ('tools/offline_cert_guard','backend','.offline-deps')),
        UX002_SHOTS=str(OUT/'browser-accepted'),AI_EVAL_RESIDENT_SHOTS=str(OUT/'resident-accepted'),
        AI_EVAL_LAYOUT_SHOTS=str(OUT/'layout-accepted'))
    selected=sys.argv[1:] or ['backend/tests']
    args=[sys.executable,'-m','pytest',*selected,'-q','--tb=short','--junitxml='+str(OUT/(label+'.xml'))]
    result=subprocess.run(args,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    (OUT/(label+'.log')).write_bytes(result.stdout)
    (OUT/(label+'.json')).write_text(json.dumps(dict(exit_code=result.returncode,fixture_only=True,device_connected=False,
        daily_instance_touched=False,python_network='loopback_only',tests=selected,
        log_sha256=hashlib.sha256(result.stdout).hexdigest()),indent=2),encoding='utf8')
    print(result.stdout.decode('utf8',errors='replace'))
    raise SystemExit(result.returncode)
