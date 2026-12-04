"""Project authoring: shared built-ins are read-only templates, never another project's rows."""
from types import SimpleNamespace
from fastapi import APIRouter
from app.api.routes import P,W,D,base,ok,store_rule
from app import models as m, schemas as s
from app.repositories.scoped import add,one,rows
from app.services.tasks import lock,conflict
from app.evaluation.providers import evaluate,snapshot
from sqlalchemy import select
router=APIRouter(prefix='/api/v1'+base)
PUBLIC=[dict(name=name,rule=s.Rule(**rule).model_dump()) for name,rule in [
 ('文本不等',dict(kind='not_equal',value='error')),('布尔判断',dict(kind='boolean',value='true')),('数值至少',dict(kind='number_ge',value='1')),('数值至多',dict(kind='number_le',value='1')),('文本相等',dict(kind='exact',value='ok')),('包含文本',dict(kind='contains',value='ok')),('不含文本',dict(kind='not_contains',value='error')),('正则匹配',dict(kind='regex',value='.+')),('字段存在',dict(kind='field_exists',value='/output')),('已观测行为',dict(kind='behavior',value='route',state='completed')),('回答相关性',dict(kind='ai_geval',value='回复是否切题且回答了问题？',threshold=.7))]]

@router.get('/metric-library')
def library(p=P,db=D): return ok(dict(public=PUBLIC,project=rows(db,m.Metric,p.id)))

@router.post('/metric-drafts',status_code=201)
def create_draft(body:s.MetricIn,p=W,db=D):
    item=add(db,m.Metric,p.id,name=body.name,draft=body.rule.model_dump()); db.commit(); return ok(item)

@router.put('/metric-drafts/{mid}')
def edit_draft(mid:str,body:s.Rule,p=W,db=D):
    lock(db); item=one(db,m.Metric,p.id,mid); item.draft=body.model_dump(); db.commit(); return ok(item)

@router.post('/metric-drafts/{mid}/publish',status_code=201)
def publish(mid:str,p=W,db=D):
    lock(db); item=one(db,m.Metric,p.id,mid)
    if not item.draft: conflict('没有待发布草稿')
    rule=s.Rule.model_validate(item.draft); item.draft=None; return store_rule(mid,rule,p,db)

class Trial(s.Body):
    rule:s.Rule
    question:s.Input
    output:s.Input
    reference:s.Input|None=None

@router.post('/metric-trial')
def trial(body:Trial,p=W,db=D):
    resp=SimpleNamespace(status='succeeded',turn_id=1,output=body.output,extensions={})
    return ok(evaluate(body.rule,body.question,resp,None,snapshot(body.rule,js.settings(db,p.id)),{'reference':body.reference}))

@router.get('/metric-versions/{vid}/usage')
def usage(vid:str,p=P,db=D):
    one(db,m.MetricVersion,p.id,vid); st=select(m.CaseResult.run_id,m.TurnResult.id.label('turn'),m.MetricResult.status).select_from(m.MetricResult).join(m.TurnResult,m.TurnResult.id==m.MetricResult.turn_result_id).join(m.CaseResult,m.CaseResult.id==m.TurnResult.case_result_id).where(m.MetricResult.project_id==p.id,m.MetricResult.metric_version_id==vid)
    return ok([dict(x) for x in db.execute(st).mappings()])

class PromptDraft(s.Body): content:s.Input
class NewPrompt(PromptDraft): name:s.Name

@router.get('/prompts')
def prompts(p=P,db=D): return ok(rows(db,m.Prompt,p.id))

@router.post('/prompts',status_code=201)
def new_prompt(body:NewPrompt,p=W,db=D):
    v=add(db,m.Prompt,p.id,name=body.name,draft=body.content);db.commit();return ok(v)

@router.put('/prompts/{key}/draft')
def save_prompt(key:str,body:PromptDraft,p=W,db=D):
    lock(db);v=one(db,m.Prompt,p.id,key);v.draft=body.content;db.commit();return ok(v)

@router.post('/prompts/{key}/publish',status_code=201)
def release_prompt(key:str,p=W,db=D):
    from app.repositories.scoped import next_number
    lock(db);v=one(db,m.Prompt,p.id,key)
    if not v.draft: conflict('没有待发布草稿')
    n=next_number(db,m.PromptVersion,p.id,prompt_id=key);r=add(db,m.PromptVersion,p.id,prompt_id=key,number=n,content=v.draft);v.draft=None;db.commit();return ok(r)

@router.get('/prompt-versions')
def prompt_versions(p=P,db=D): return ok(rows(db,m.PromptVersion,p.id,order=m.PromptVersion.number))

@router.get('/prompts/{key}/diff')
def prompt_diff(key:str,left:str,right:str,p=P,db=D):
    from difflib import unified_diff
    first,last=[one(db,m.PromptVersion,p.id,i) for i in (left,right)]
    if not first.prompt_id==last.prompt_id==key: conflict('请选择同一 Prompt 的版本')
    return ok(list(unified_diff(first.content.splitlines(),last.content.splitlines(),fromfile=f'v{first.number}',tofile=f'v{last.number}',lineterm='')))

from app.evaluation import judge_settings as js
from app.evaluation.transport import connection
from pydantic import Field, SecretStr
from fastapi import HTTPException
class JudgeSettings(s.Body):
    endpoint:str=Field(max_length=240)
    model:str=Field(pattern=r'^[a-zA-Z0-9_.:/-]{1,128}$')
    authorized:bool=False
    credential:SecretStr|None=Field(default=None,max_length=2048)
    allow_history:bool=False
    allow_evidence:bool=False

class PublicConnection(s.Body):
    endpoint: str = Field(max_length=240)
    model: str = Field(pattern=r'^[a-zA-Z0-9_.:/-]{1,128}$')


@router.get('/model-catalog',response_model=s.OK[list[PublicConnection]])
def model_catalog(p=P):
    # Operator opt-in only. Never enumerate private project configuration or probe a model.
    import json, os
    from app.evaluation.transport import origin
    try:
        raw=json.loads(os.environ.get('AI_EVAL_PUBLIC_JUDGE_CATALOG','[]'))
        if not isinstance(raw,list) or len(raw)>64: raise ValueError()
        out=[PublicConnection.model_validate(item) for item in raw]
        for item in out: origin(item.endpoint)
    except ValueError:
        raise HTTPException(422,'共享裁判目录配置无效；请联系管理员') from None
    return ok(out)


@router.get('/judge-settings')
def read_settings(p=P,db=D): return ok(js.settings(db,p.id))

@router.put('/judge-settings')
def write_settings(body:JudgeSettings,p=W,db=D):
    lock(db);return ok(js.configure(db,p.id,body))

@router.post('/judge-settings/check')
def check_settings(p=W,db=D):
    cfg=js.settings(db,p.id)
    if not cfg.get('authorized') or not js.current(cfg): conflict('未授权或需重新提供认证')
    conn=None
    try:
        conn=connection(cfg['endpoint']);secret=js.SECRETS.get(cfg['revision']);conn.request('GET','/v1/models',headers={'Authorization':'Bearer '+secret} if secret else {}); resp=conn.getresponse()
        if resp.status!=200: raise ValueError()
        import json
        raw=resp.read(262145)
        if len(raw)>262144 or not any(x.get('id')==cfg['model'] for x in json.loads(raw)['data']): raise ValueError()
        return ok({'connected':True,'model':cfg['model']})
    except Exception: raise HTTPException(422,'连接检测失败：地址、授权、模型或服务状态不可用') from None
    finally:
        if conn: conn.close()
