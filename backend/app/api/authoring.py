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
from app.evaluation.transport import connection, origin, api_path
from pydantic import Field, SecretStr
from fastapi import HTTPException
class JudgeModel(s.Body):
    id: str=Field(pattern=r'^[a-zA-Z0-9_.:/-]{1,128}$')
    label: str=Field(default='',max_length=128)

class JudgeSettings(s.Body):
    reuse_revision:str|None=Field(default=None,max_length=64)
    display_name:str=Field(default='',max_length=100)
    note:str=Field(default='',max_length=300)
    website:str=Field(default='',max_length=240)
    models:list[JudgeModel]=Field(default_factory=list,max_length=100)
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

class ModelLookup(s.Body):
    reuse_revision:str|None=Field(default=None,max_length=64)
    endpoint:str=Field(min_length=1,max_length=240)
    credential:SecretStr|None=Field(default=None,max_length=2048)


def model_ids(endpoint, secret):
    import json, re
    try: origin(endpoint)
    except ValueError as exc: raise HTTPException(422,str(exc)) from None
    conn=None
    try:
        conn=connection(endpoint)
        conn.request('GET',api_path(endpoint,'models'),headers={'Authorization':'Bearer '+secret} if secret else {})
        resp=conn.getresponse()
        if resp.status in (401,403): raise HTTPException(422,'服务拒绝了访问。请检查 API Key 与账户的 API 权限。')
        if resp.status in (404,405,501): raise HTTPException(422,'服务不支持模型列表。可以手动填写模型 ID 并保存；连接尚未验证。')
        if resp.status!=200: raise ValueError()
        raw=resp.read(8*1024*1024+1)
        if len(raw)>8*1024*1024: raise HTTPException(422,'模型目录过大，请手动添加模型 ID。')
        try: rows=json.loads(raw)['data']
        except (ValueError, KeyError, TypeError): rows=None
        if not isinstance(rows,list): raise HTTPException(422,'此服务未返回兼容的模型目录。可手动添加模型 ID。')
        return sorted({row['id'] for row in rows if isinstance(row,dict) and isinstance(row.get('id'),str) and row['id']!=secret and re.fullmatch(r'[a-zA-Z0-9_.:/-]{1,128}',row['id'])})
    except HTTPException: raise
    except Exception: raise HTTPException(422,'无法读取模型列表。请检查服务地址、网络和服务状态；未进行评分。') from None
    finally:
        if conn: conn.close()


@router.post('/judge-settings/models')
def discover_models(body:ModelLookup,p=W,db=D):
    # Metadata only; a saved secret requires the same project, endpoint and revision.
    secret=js.secret_for(js.settings(db,p.id),body); db.rollback()
    return ok(model_ids(body.endpoint,secret))


@router.post('/judge-settings/check')
def check_settings(p=W,db=D):
    cfg=js.settings(db,p.id)
    if not cfg.get('authorized') or not js.current(cfg): conflict('未授权或需重新提供认证')
    db.rollback()
    if cfg['model'] not in model_ids(cfg['endpoint'],js.SECRETS.get(cfg['revision'])):
        raise HTTPException(422,'服务可连接，但列表中没有这个模型。请核对模型 ID 或账户权限。')
    return ok({'connected':True,'model':cfg['model']})


@router.post('/judge-settings/fixed-probe')
def fixed_probe(p=W,db=D):
    """Send one fixed message to the selected model only on explicit request."""
    import json, os
    from app.evaluation.transport import ZHIPU_BASE, base_parts
    cfg=js.settings(db,p.id)
    if not cfg.get('authorized') or not js.current(cfg): conflict('请先保存已授权的裁判配置。')
    endpoint=cfg['endpoint']
    legacy=base_parts(endpoint)==base_parts(ZHIPU_BASE) and os.getenv('AI_EVAL_ZHIPU_FIXED_PROBE')=='1'
    if not legacy and os.getenv('AI_EVAL_FIXED_PROBE')!='1': raise HTTPException(422,'此实例没有启用试发消息。')
    db.rollback()
    conn=None
    try:
        conn=connection(endpoint); secret=js.SECRETS.get(cfg['revision'])
        headers={'Content-Type':'application/json',**({'Authorization':'Bearer '+secret} if secret else {})}
        body={'model':cfg['model'],'messages':[{'role':'user','content':'Reply only with OK.'}],'max_tokens':128}
        if legacy: body['thinking']={'type':'disabled'}
        conn.request('POST',api_path(endpoint,'chat/completions'),json.dumps(body),headers)
        resp=conn.getresponse(); raw=resp.read(65537)
        if resp.status in (401,403): raise HTTPException(422,'服务拒绝认证，请核对标准 API Key 与模型权限。')
        if resp.status==429: raise HTTPException(422,'服务限流或余额不足，请查看服务商控制台。')
        if resp.status!=200 or len(raw)>65536: raise ValueError()
        text=json.loads(raw)['choices'][0]['message']['content']
        if not isinstance(text,str) or not text.strip(): raise ValueError()
        return ok({'connected':True,'model':cfg['model']})
    except HTTPException: raise
    except Exception: raise HTTPException(422,'未确认成功。请核对模型 ID、服务与网络；不会自动重试。') from None
    finally:
        if conn: conn.close()

class ApprovalAddress(s.Body):
    endpoint:str=Field(min_length=1,max_length=240)

class ApprovalProof(ApprovalAddress):
    code:SecretStr=Field(min_length=12,max_length=12)


def require_local_operator_flow(request):
    host=request.url.hostname
    if not request.client or request.client.host not in ('127.0.0.1','::1') or host not in ('127.0.0.1','localhost','::1') or (request.headers.get('origin') and request.headers['origin']!=str(request.base_url).rstrip('/')):
        raise HTTPException(403,'请在运行中台的电脑上确认新地址。')

from fastapi import Request
from app.evaluation import local_approval

@router.post('/judge-settings/address-request')
def request_address(body:ApprovalAddress,request:Request,p=W):
    require_local_operator_flow(request);return ok(local_approval.begin(p.id,body.endpoint))

@router.post('/judge-settings/address-confirm')
def confirm_address(body:ApprovalProof,request:Request,p=W):
    require_local_operator_flow(request);return ok(local_approval.finish(p.id,body.endpoint,body.code.get_secret_value()))

@router.delete('/prompts/{key}')
def delete_prompt(key: str, p=W, db=D):
    lock(db)
    db.refresh(p)
    if p.archived: conflict('归档项目只读。')
    prompt = one(db,m.Prompt,p.id,key)
    versions = rows(db,m.PromptVersion,p.id,prompt_id=key)
    ids = {v.id for v in versions}
    if (p.profile or {}).get('prompt_version_id') in ids:
        conflict('这是项目默认 Prompt。请先更换或取消默认版本。')
    for snap in db.scalars(select(m.Run.snapshot).where(m.Run.project_id==p.id)):
        if snap.get('request',{}).get('prompt_version_id') in ids or (snap.get('prompt') or {}).get('version_id') in ids:
            conflict('历史评测引用了此 Prompt，不能删除。可编辑草稿并发布新版本。')
    for version in versions: db.delete(version)
    db.flush()
    db.delete(prompt); db.commit()
    return ok(True)

class DefaultPrompt(s.Body):
    version_id: s.Id | None = None
    target_id: s.Id | None = None

@router.put('/default-prompt')
def set_default_prompt(body: DefaultPrompt,p=W,db=D):
    from app.api.routes import update_profile
    lock(db); db.refresh(p)
    if p.archived: conflict('归档项目只读。')
    profile = dict(p.profile or {},prompt_version_id=body.version_id)
    if body.target_id: profile['target_id']=body.target_id
    return update_profile(s.ProjectProfile(**profile),p,db)
