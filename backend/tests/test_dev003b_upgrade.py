"""Populated A (0003) with non-null hybrid scores, upgraded using SQLite online backup."""
from contextlib import closing
from hashlib import sha256
import json,os,sqlite3
from test_http import command,ROOT


def test_populated_a_backup_only(tmp_path):
    a=tmp_path/'a.sqlite'; b=tmp_path/'b.sqlite'; env=dict(os.environ,AI_EVAL_DB=str(a),PYTHONPATH=str(ROOT/'backend'))
    command(env,'alembic','upgrade','0003')
    with closing(sqlite3.connect(a)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        def row(table,**fields): db.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",list(fields.values()))
        row('projects',id='p',name='A',token_hash=sha256(b'fixture').hexdigest(),archived=False);pid=dict(project_id='p');row('targets',**pid,id='t',name='mock',adapter='mock.llm');row('metrics',**pid,id='m',name='AI');row('metric_versions',**pid,id='v',metric_id='m',number=1,rule=json.dumps(dict(kind='ai_geval',value='relevant',threshold=.7)));row('runs',**pid,id='r',target_id='t',created_at='A-time',execution='succeeded',assessment='passed',source='mock',snapshot='{"kind":"instant"}');row('case_results',**pid,id='c',run_id='r',execution='succeeded',assessment='passed');row('turn_results',**pid,id='tr',case_result_id='c',turn_id=1,execution='succeeded',output='fixture',source='mock',extensions='{}',evidence='unavailable');row('metric_results',**pid,id='s',turn_result_id='tr',metric_version_id='v',status='passed',reason='protocol fixture',provider='deepeval',judge_config='{"model":"fixture"}',duration_ms=23.5,score=.8);db.commit()
        with closing(sqlite3.connect(b)) as dst: db.backup(dst)
    digest=sha256(a.read_bytes()).digest(); command(dict(env,AI_EVAL_DB=str(b)),'alembic','upgrade','head')
    with closing(sqlite3.connect(a)) as src, closing(sqlite3.connect(b)) as dst:
        for table, in src.execute("select name from sqlite_master where type='table' and name!='alembic_version'"):
            old=src.execute(f'select * from {table}');cols=','.join(x[0] for x in old.description);assert old.fetchall()==dst.execute(f'select {cols} from {table}').fetchall()
        assert src.execute('select version_num from alembic_version').fetchone()==('0003',);assert dst.execute('select version_num from alembic_version').fetchone()==('0012',);assert not dst.execute('pragma foreign_key_check').fetchall()
    assert sha256(a.read_bytes()).digest()==digest


