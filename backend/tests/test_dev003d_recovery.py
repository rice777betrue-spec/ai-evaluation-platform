import subprocess, sys
from test_http import ROOT, API, migrated, server
from test_dev003c_experiments import fixture_pair, ready


def test_restore_read_then_execute(migrated,tmp_path):
    env,path=migrated
    def copy(src,dst,check=True):
        return subprocess.run([sys.executable,str(ROOT/'scripts/sqlite-copy.py'),str(src),str(dst)],check=check,capture_output=True)
    with server(env,path) as c:
        a=API(c);body=fixture_pair(a);l,r=ready(a,body);report='/reports/tasks/'+l['run_id'];before=a.do('GET',report)
        archive=tmp_path/'backup.sqlite';copy(path,archive);assert copy(path,archive,False).returncode!=0
    restore=tmp_path/'restored.sqlite';copy(archive,restore)
    with server(dict(env,AI_EVAL_DB=str(restore)),restore) as c:
        restored=API(c,a.project);assert restored.do('GET',report)==before
        body['client_key']='after-restore';new,_=ready(restored,body);assert new['id']!=l['id'];assert restored.do('GET',report)==before
    with server(env,path) as c:assert len(API(c,a.project).do('GET','/experiments'))==2
