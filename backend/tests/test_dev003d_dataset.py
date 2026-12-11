import json
import os
import sqlite3
from contextlib import closing
from playwright.sync_api import expect, sync_playwright
from test_http import API, ROOT, migrated, server, command


def test_upgrade_accepted_c_preserves_cases(tmp_path):
    path=tmp_path/'isolated.sqlite'; env=dict(os.environ,AI_EVAL_DB=str(path),PYTHONPATH=str(ROOT/'backend'))
    command(env,'alembic','upgrade','0009')
    with closing(sqlite3.connect(path)) as db:
        db.execute("insert into projects(id,name,token_hash,archived) values('p','fixture','digest',0)");db.execute("insert into datasets(id,project_id,name) values('d','p','fixture')");db.execute("insert into dataset_versions(id,project_id,dataset_id,number) values('v','p','d',1)");db.execute('insert into test_cases(id,project_id,version_id,name,turns) values(?,?,?,?,?)',('c','p','v','保留历史','["hi"]'));db.commit()
    command(env,'alembic','upgrade','head')
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('select name,turns,category from test_cases').fetchall()==[('保留历史','["hi"]',None)];assert not db.execute('pragma foreign_key_check').fetchall()


def test_exchange_requires_publication_and_switch_resets_detail(migrated,tmp_path):
    with server(*migrated) as c,sync_playwright() as pw:
        a=API(c);d=a.post('/datasets',{'name':'交换集'});v=a.case(d['id'],['旧输入']);bproj=API(c)
        p=pw.chromium.launch(executable_path=os.getenv('AI_EVAL_BROWSER')).new_page();p.goto(str(c.base_url).rstrip('/')+'/#projects');f=lambda n:p.get_by_label(n,exact=True);b=lambda n:p.get_by_role('button',name=n,exact=True)
        for project in (bproj,a):f('已有项目令牌').fill(project.project['token']);b('重新授权').click();expect(f('当前项目')).to_have_value(project.project['id'])
        b('测试数据集').click();b('交换集').click();f('已发布版本').select_option(index=1);p.locator('summary').filter(has_text='导出用例').click()
        with p.expect_download() as dl:b('导出用例 JSON').click()
        file=tmp_path/'cases.json';dl.value.save_as(file);doc=json.loads(file.read_text('utf8'));assert doc['cases'][0]['turns']==['旧输入'] and a.project['token'] not in file.read_text('utf8')
        doc['cases'][0].update(name='导入用例',category='模型能力');file.write_text(json.dumps(doc),'utf8');b('导入数据集').click();f('导入数据集文件').set_input_files(file);expect(p.get_by_text('数据预览 · 1 条有效 / 0 条错误',exact=True)).to_be_visible();f('导入方式').select_option('replace');f('目标数据集').select_option(d['id']);assert len(a.do('GET',f"/datasets/{d['id']}/versions"))==1;b('确认导入并发布新版本').click();expect(f('已发布版本').locator('option:checked')).to_have_text('版本 2');assert a.do('GET','/overview')['published_cases']==1
        p.locator('summary').filter(has_text='AI 生成候选').click();b('生成候选').click();expect(p.get_by_text('未配置本项目已授权',exact=False)).to_be_visible()
        p.evaluate("location.hash='report/unknown'");expect(p.get_by_role('heading',name='任务评测报告')).to_be_visible();f('当前项目').select_option(bproj.project['id']);expect(p).to_have_url(str(c.base_url).rstrip('/')+'/#reports');expect(p.get_by_text('暂无任务报告')).to_be_visible()
