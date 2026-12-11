from hashlib import sha256
from pydantic import Field
from secrets import token_urlsafe
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, text
from app.core.db import session
from app import models as m, schemas as s
from app.adapters.registry import registry, PRODUCT_KEYS
from app.adapters.xiyue.bindings import BindingError, catalogue
from app.adapters.xiyue.transport import Offline
from app.adapters.xiyue.protocol import ProtocolError
from app.repositories.scoped import add, one, rows, next_number
from app.services.runs import capabilities, case_detail
from app.services import tasks as ts
from app.services.resident_connections import prepare_submission, prepare as prepare_resident
import time

api = APIRouter(
    prefix="/api/v1",
    responses={n: {"model": s.Failure} for n in (401, 404, 409, 422, 500)},
)
D = Depends(session)
bearer = HTTPBearer(auto_error=False)


def ok(value):
    return {"data": value, "error": None}


def principal(request: Request, auth: HTTPAuthorizationCredentials | None = Depends(bearer), db=D):
    if not auth:
        # An explicitly invalid Authorization header must never fall back to a cookie.
        if request.headers.get("authorization"):
            raise HTTPException(401, "Invalid project token")
        from app.services.browser_session import project_for_request
        return project_for_request(request, db)
    p = db.scalar(
        select(m.Project).filter_by(
            token_hash=sha256(auth.credentials.encode()).hexdigest()
        )
    )
    if not p:
        raise HTTPException(
            401, "Invalid project token", headers={"WWW-Authenticate": "Bearer"}
        )
    return p


def project(pid: str, p=Depends(principal)):
    if p.id != pid:
        raise HTTPException(404, "Resource not found")
    return p


def writable(p=Depends(project)):
    if p.archived:
        raise HTTPException(409, "Project is archived")
    return p


P = Depends(project)
W = Depends(writable)
base = "/projects/{pid}"


@api.get("/health", response_model=s.OK[dict[str, str]])
def health(db=D):
    db.execute(text("SELECT 1 FROM projects LIMIT 1"))
    return ok({"status": "ok", "api": "v1", "build": __import__("os").environ.get("AI_EVAL_BUILD", "development")})


@api.post("/projects", status_code=201, response_model=s.OK[s.Created])
def create_project(body: s.Named, db=D):
    token = token_urlsafe(32)
    p = m.Project(name=body.name, token_hash=sha256(token.encode()).hexdigest())
    db.add(p)
    db.commit()
    return ok(dict(id=p.id, name=p.name, archived=p.archived, token=token))


@api.get("/projects", response_model=s.OK[list[s.ProjectOut]])
def projects(p=Depends(principal)):
    return ok([p])


@api.get(base, response_model=s.OK[s.ProjectOut])
def read_project(p=P):
    return ok(p)


@api.patch(base, response_model=s.OK[s.ProjectOut])
def rename(body: s.Named, p=W, db=D):
    p.name = body.name
    db.commit()
    return ok(p)


@api.get(base+'/profile',response_model=s.OK[s.ProjectProfile])
def read_profile(p=P):
    return ok(p.profile or {})


@api.put(base+'/profile',response_model=s.OK[s.ProjectProfile])
def update_profile(body:s.ProjectProfile,p=W,db=D):
    target=one(db,m.Target,p.id,body.target_id) if body.target_id else None
    if body.metric_version_id: one(db,m.MetricVersion,p.id,body.metric_version_id)
    if body.dataset_id: one(db,m.Dataset,p.id,body.dataset_id)
    if body.dataset_version_id:
        v=one(db,m.DatasetVersion,p.id,body.dataset_version_id)
        if v.dataset_id!=body.dataset_id: raise HTTPException(422,'数据集与所选版本不匹配')
    if body.prompt_version_id:
        one(db,m.PromptVersion,p.id,body.prompt_version_id)
        if not target: raise HTTPException(422,'请先选择支持 Prompt 的默认对象')
        with registry.lease_target(p.id,target.id,target.adapter) as adapter:
            caps=capabilities(adapter)
            if caps['mode']!='model' or not caps['system_prompt']: raise HTTPException(422,'该对象不支持测试 Prompt')
    p.profile=body.model_dump()
    db.commit()
    return ok(p.profile)


@api.post(base + "/archive", response_model=s.OK[s.ProjectOut])
def archive(p=W, db=D):
    ts.lock(db)
    if db.scalar(select(m.Run.id).where(m.Run.project_id==p.id,m.Run.lifecycle.in_(ts.ACTIVE)).limit(1)):
        ts.conflict("Finish or stop active tasks before archive")
    p.archived = True
    db.commit()
    return ok(p)


@api.get(base + '/xiyue-bindings', response_model=s.OK[list[dict]])
def product_bindings(p=P):
    return ok([dict(id=b.target_id,name=b.name,adapter=b.adapter,environment=b.environment,revision=b.revision,
                    expected_manifest_id=b.manifest['manifest_id']) for b in catalogue() if b.project_id==p.id])


def verify_product(adapter):
    try:
        return adapter.verify()
    except (Offline, TimeoutError, ProtocolError):
        raise HTTPException(409,'未验证连接：请核对专用测试服务、双向证书、加载状态和已批准的版本清单。未发送测试问题。') from None


@api.post(base + "/targets", status_code=201, response_model=s.OK[s.TargetOut])
def create_target(body: s.TargetIn, p=W, db=D):
    if body.adapter in PRODUCT_KEYS:
        if not body.binding_id: raise HTTPException(422,'请选择当前项目已获批准的测试环境绑定')
        with registry.lease_target(p.id,body.binding_id,body.adapter) as adapter:
            verify_product(adapter)  # Network I/O before acquiring the DB write lock.
            ts.lock(db); ts.ensure_active(db,p.id); adapter.current()
            existing=db.get(m.Target,body.binding_id)
            if existing:
                if existing.project_id!=p.id or existing.adapter!=body.adapter: raise HTTPException(409,'绑定不可用')
                return ok(existing)
            row=add(db,m.Target,p.id,id=body.binding_id,name=body.name,adapter=body.adapter)
            db.commit(); return ok(row)
    if body.binding_id is not None or body.adapter not in registry.factories:
        raise HTTPException(422, "Unknown adapter")
    row = add(db, m.Target, p.id, name=body.name, adapter=body.adapter)
    db.commit()
    return ok(row)


@api.get(base + "/targets", response_model=s.OK[list[s.TargetOut]])
def targets(p=P, db=D):
    return ok(rows(db, m.Target, p.id))


@api.get(base + "/targets/{ident}/capabilities", response_model=s.OK[dict])
def target_capabilities(ident: str, p=P, db=D):
    target = one(db, m.Target, p.id, ident)
    from app.services import connections as cn
    managed=cn.connection(db,p.id,target.id)
    if managed and target.adapter in PRODUCT_KEYS:
        state,message=cn.status(db,managed)
        caps=(managed.verified or {}).get("capabilities")
        if not caps: raise HTTPException(409,message)
        return ok({**caps,"dispatch_ready":(managed.enabled and bool(managed.credential_id) if managed.config.get("base_url","").endswith("/eval/v2") else state=="verified"),"connection_message":message,"suggested_timeout_ms":managed.config.get("suggested_timeout_ms"),"actual_version":(managed.verified or {}).get("version")})
    with registry.lease_target(p.id,target.id,target.adapter) as adapter:
        descriptor=capabilities(adapter)
        if target.adapter in PRODUCT_KEYS: descriptor['suggested_timeout_ms']=adapter.b.suggested_timeout_ms
        return ok(descriptor)


@api.post(base + "/datasets", status_code=201, response_model=s.OK[s.DatasetOut])
def dataset(body: s.Named, p=W, db=D):
    row = add(db, m.Dataset, p.id, name=body.name)
    db.commit()
    return ok(row)


@api.get(base + "/datasets", response_model=s.OK[list[s.DatasetOut]])
def datasets(p=P, db=D):
    return ok(rows(db, m.Dataset, p.id))


@api.post(
    base + "/datasets/{ident}/versions",
    status_code=201,
    response_model=s.OK[s.Published],
)
def publish_cases(ident: str, body: s.Publish, p=W, db=D):
    one(db, m.Dataset, p.id, ident)
    filters = {"dataset_id": ident}
    n = next_number(db, m.DatasetVersion, p.id, **filters)
    if body.base_number is not None and body.base_number != n-1:
        ts.conflict("Dataset changed; reload latest version")
    v = add(db, m.DatasetVersion, p.id, **filters, number=n)
    for c in body.cases:
        for mid in (c.spec.metric_version_ids if c.spec else []):
            one(db, m.MetricVersion, p.id, mid)
    cases = [
        add(db, m.TestCase, p.id, version_id=v.id, **c.model_dump()) for c in body.cases
    ]
    db.commit()
    return ok(dict(id=v.id, project_id=p.id, dataset_id=ident, number=n, cases=cases))


@api.get(base + "/datasets/{ident}/versions", response_model=s.OK[list[s.VersionOut]])
def versions(ident: str, p=P, db=D):
    one(db, m.Dataset, p.id, ident)
    return ok(
        rows(
            db, m.DatasetVersion, p.id, dataset_id=ident, order=m.DatasetVersion.number
        )
    )


@api.get(base + "/dataset-versions/{ident}/cases", response_model=s.OK[list[s.CaseOut]])
def cases(ident: str, p=P, db=D):
    one(db, m.DatasetVersion, p.id, ident)
    return ok(rows(db, m.TestCase, p.id, version_id=ident))


@api.get(base + "/metrics", response_model=s.OK[list[s.MetricOut]])
def metrics(p=P, db=D):
    return ok(rows(db, m.Metric, p.id))


@api.post(base + "/metrics", status_code=201, response_model=s.OK[s.MetricVersionOut])
def metric(body: s.MetricIn, p=W, db=D):
    row = add(db, m.Metric, p.id, name=body.name)
    return store_rule(row.id, body.rule, p, db)


def store_rule(ident, rule, p, db):
    n = next_number(db, m.MetricVersion, p.id, metric_id=ident)
    v = add(
        db, m.MetricVersion, p.id, metric_id=ident, number=n, rule=rule.model_dump()
    )
    db.commit()
    return ok(v)


@api.post(
    base + "/metrics/{ident}/versions",
    status_code=201,
    response_model=s.OK[s.MetricVersionOut],
)
def metric_revision(ident: str, body: s.Rule, p=W, db=D):
    one(db, m.Metric, p.id, ident)
    return store_rule(ident, body, p, db)


@api.get(
    base + "/metrics/{ident}/versions", response_model=s.OK[list[s.MetricVersionOut]]
)
def metric_versions(ident: str, p=P, db=D):
    one(db, m.Metric, p.id, ident)
    return ok(
        rows(db, m.MetricVersion, p.id, metric_id=ident, order=m.MetricVersion.number)
    )


@api.post(base + "/runs", status_code=201, response_model=s.OK[s.RunOut])
def submit(body: s.Submit, p=W, db=D, request_key: str | None = Header(None,alias='Idempotency-Key',min_length=1,max_length=128,description='Required for a real product; reuse for the same submission.')):
    submission=ts.legacy_body(db,p.id,body,request_key)
    prepare_submission(db,p.id,submission)
    ts.lock(db); db.refresh(p)
    if p.archived: ts.conflict("Project is archived")
    run=ts.enqueue(db,p.id,submission,legacy=True,legacy_isolation=body.require_isolation)
    while run.lifecycle not in (*ts.TERMINAL, 'paused'):
        db.rollback(); time.sleep(.04); db.refresh(run)
    return ok(run)


@api.get(base + "/runs", response_model=s.OK[list[s.RunOut]])
def runs(p=P, db=D):
    return ok(rows(db, m.Run, p.id, order=m.Run.created_at.desc()))


@api.get(base + "/runs/{ident}", response_model=s.OK[s.RunOut])
def run(ident: str, p=P, db=D):
    return ok(one(db, m.Run, p.id, ident))


@api.get(
    base + "/runs/{ident}/case-results", response_model=s.OK[list[s.CaseResultOut]]
)
def results(ident: str, p=P, db=D):
    one(db, m.Run, p.id, ident)
    return ok(rows(db, m.CaseResult, p.id, run_id=ident))


@api.get(base + "/case-results/{ident}", response_model=s.OK[s.CaseDetail])
def result(ident: str, p=P, db=D):
    return ok(case_detail(db, p.id, one(db, m.CaseResult, p.id, ident)))


@api.get(base + "/traces/{ident}", response_model=s.OK[s.TraceOut])
def trace(ident: str, p=P, db=D):
    return ok(one(db, m.TraceRow, p.id, ident))


@api.get(base + "/traces/{ident}/spans", response_model=s.OK[list[s.SpanOut]])
def spans(ident: str, p=P, db=D):
    one(db, m.TraceRow, p.id, ident)
    return ok(rows(db, m.SpanRow, p.id, trace_id=ident))


@api.post(base+'/tasks',status_code=202,response_model=s.OK[s.RunOut])
def task(body:s.Task,request:Request,p=W,db=D):
    if body.previous_run_id and not rows(db,m.Run,p.id,client_key=body.client_key):
        previous=one(db,m.Run,p.id,body.previous_run_id)
        key=(p.id,previous.target_id,previous.snapshot.get('conversation'))
        if request.app.state.worker.conversation_state(key)!='active':
            ts.conflict('会话已关闭、待机或过期；请开始新对话。未发送历史问题。')
    prepare_submission(db,p.id,body)
    ts.lock(db); return ok(ts.enqueue(db,p.id,body))


@api.get(base+'/tasks/{ident}/progress',response_model=s.OK[dict])
def progress(ident:str,p=P,db=D):
    row=one(db,m.Run,p.id,ident)
    return ok(dict(lifecycle=row.lifecycle,**ts.stats(rows(db,m.CaseResult,p.id,run_id=ident))))


@api.post(base+'/tasks/{ident}/control/{action}',response_model=s.OK[s.RunOut])
def control(ident:str,action:str,p=W,db=D):
    return ok(ts.transition(db,p.id,ident,action))


@api.post(base+'/tasks/{ident}/repeat',status_code=202,response_model=s.OK[s.RunOut])
def repeat(ident:str,body:s.Reevaluate,p=W,db=D):
    old=one(db,m.Run,p.id,ident)
    if not db.scalar(select(m.Run.id).filter_by(project_id=p.id,client_key=body.client_key)):
        prepare_resident(db,p.id,old.target_id)
    return ok(ts.repeat(db,p.id,ident,body))


@api.post(base+'/tasks/{ident}/scores',response_model=s.OK[s.ScoreOut])
def rescore(ident:str,body:s.Rescore,p=W,db=D):
    return ok(ts.rescore(db,p.id,ident,body.metric_version_id))


@api.get(base+'/overview',response_model=s.OK[dict])
def overview(days:int=30,target_id:str='',scope:str='',p=P,db=D):
    if days not in (0,7,30,90): raise HTTPException(422,'时间范围须为7、30、90天或全部')
    if scope not in ('','xiyue.business','xiyue.model','mock','unverified'): raise HTTPException(422,'未知统计范围')
    from app.services.analytics import dashboard
    dashboard_data=dashboard(db,p.id,days,target_id,scope)
    from collections import Counter
    states=Counter(db.scalars(select(m.Run.lifecycle).filter_by(project_id=p.id)))
    from sqlalchemy import func
    from typing import get_args
    v=m.DatasetVersion; tc=m.TestCase; cr=m.CaseResult
    latest=select(v.dataset_id,func.max(v.number).label('n')).filter_by(project_id=p.id).group_by(v.dataset_id).subquery()
    count=db.scalar(select(func.count(tc.id)).join(v,v.id==tc.version_id).join(latest,(v.dataset_id==latest.c.dataset_id)&(v.number==latest.c.n)).where(tc.project_id==p.id))
    unresolved=db.scalar(select(func.count(m.FailureCase.id)).filter_by(project_id=p.id).where(m.FailureCase.state!='fixed'))
    # Totals describe project workload; quality always compares like with like.
    run=m.Run; target=m.Target
    results=db.execute(select(cr.run_id,cr.execution,cr.assessment,tc.category,run.source,target.adapter,run.lifecycle,run.created_at)
        .join(run,(run.id==cr.run_id)&(run.project_id==p.id)).join(target,(target.id==run.target_id)&(target.project_id==p.id))
        .outerjoin(tc,(cr.case_id==tc.id)&(tc.project_id==p.id)).where(cr.project_id==p.id)
        .order_by(run.created_at.desc(),run.id.desc())).all()
    groups={}
    for row in results:
        bucket=row.adapter if row.source=='real' and row.adapter in PRODUCT_KEYS else row.source
        groups.setdefault(bucket,[]).append(row)
    def quality(group):
        last=next((r.run_id for r in group if r.lifecycle=='completed'),None)
        return dict(latest=ts.stats([r for r in group if r.run_id==last]),
            capabilities={k:ts.stats([r for r in group if r.category==k]) for k in get_args(s.Category)},
            uncategorized=sum(r.category is None for r in group),**ts.stats(group))
    by_source={k:quality(group) for k,group in groups.items()}
    default=next(iter(groups),None)
    return ok(dict(dashboard=dashboard_data,tasks=sum(states.values()),states=states,published_cases=count,unresolved=unresolved,
        quality_source=default,quality_by_source=by_source,**(by_source[default] if default else quality([]))))


@api.get(base+'/targets/{ident}/health',response_model=s.OK[dict])
def target_health(ident:str,p=P,db=D):
    t=one(db,m.Target,p.id,ident)
    with registry.lease_target(p.id,t.id,t.adapter) as adapter:
        if t.adapter in PRODUCT_KEYS:
            version=verify_product(adapter); adapter.book.available()
            return ok(dict(healthy=True,source='real',version=version))
        return ok(dict(healthy=adapter.health_check(),source=adapter.get_capabilities().source))


@api.post(base+'/tasks/{ident}/end-conversation',response_model=s.OK[dict])
def end_product_conversation(ident:str,p=W,db=D):
    r=one(db,m.Run,p.id,ident); snap=r.snapshot
    if snap.get('kind')!='instant' or r.lifecycle!='completed' or snap['target']['adapter'] not in PRODUCT_KEYS:
        ts.conflict('只能结束已完成的真实产品即时会话')
    if db.scalar(select(m.Run.id).filter_by(project_id=p.id).where(m.Run.snapshot['previous'].as_string()==ident)):
        ts.conflict('该回合已有后继，请在最后一轮结束会话')
    cr=rows(db,m.CaseResult,p.id,run_id=ident)[0]; turns=rows(db,m.TurnResult,p.id,case_result_id=cr.id)
    ext=(turns[-1].extensions.get('xiyue') if turns else None) or {}
    with registry.lease_target(p.id,r.target_id,snap['target']['adapter']) as adapter:
        if adapter.b.snapshot()!=snap['target'].get('xiyue') or not ext.get('session_id'):
            ts.conflict('无法确认原会话绑定；请管理员核对回执')
        # Bind the cleanup to a persisted turn, not a session handle supplied by the browser.
        adapter.end_if_active(ext['session_id'])
    return ok(dict(closed=True))


@api.post(base+'/tasks/{ident}/save-case',status_code=201,response_model=s.OK[s.Published])
def save_instant(ident:str,body:s.SaveInstant,p=W,db=D):
    ts.lock(db); r=one(db,m.Run,p.id,ident)
    if r.snapshot.get('kind')!='instant' or r.lifecycle!='completed': ts.conflict('Expected completed conversation turn')
    versions=rows(db,m.DatasetVersion,p.id,dataset_id=body.dataset_id,order=m.DatasetVersion.number.desc())
    cases=[s.CaseIn(name=c.name,turns=c.turns,references=c.references,category=c.category,spec=c.spec) for c in rows(db,m.TestCase,p.id,version_id=versions[0].id)] if versions else []
    from app.core.limits import MAX_CASES
    if len(cases)>=MAX_CASES: raise HTTPException(422,'Dataset version limit reached')
    cases.append(s.CaseIn(name=body.name,turns=r.snapshot['history']))
    return publish_cases(body.dataset_id,s.Publish(cases=cases),p,db)


@api.get(base+'/tasks',response_model=s.OK[list[dict]])
def task_list(p=P,db=D):
    cols=[m.Run.id,m.Run.created_at,m.Run.source,m.Run.target_id,m.Run.execution,m.Run.lifecycle,m.Run.assessment]
    return ok([dict(r) for r in db.execute(select(*cols).filter_by(project_id=p.id).order_by(m.Run.created_at.desc())).mappings()])

from app.services import tracing
from fastapi import Query

@api.get(base+'/history-connection', include_in_schema=False)
def history_connection(request: Request, p=P):
    # Only the authenticated, explicitly scoped local inspection host sets this state.
    history = getattr(request.state, 'history_review', None)
    if history is None:
        raise HTTPException(404, 'Resource not found')
    return ok(history)


@api.get(base+'/trace-search')
def trace_search(request:Request,q:str=Query('',max_length=150),state:str='',session:str='',offset:int=Query(0,ge=0),experiment:str='',version:str=Query('',max_length=64),day:str=Query('',pattern=r'^$|^[0-9]{4}-[0-9]{2}-[0-9]{2}$'),p=P,db=D):
    scope = getattr(request.state, 'history_review', None)
    return ok(tracing.query(db,p.id,q,state,session,offset,experiment,version,day,
        review=(scope['run_id'], scope['turn_id']) if scope is not None else None))

@api.get(base+'/trace-turns/{tid}')
def trace_turn(tid:str,p=P,db=D):
    return ok(tracing.detail(db,p.id,tid))

class ProjectDetails(s.Named):
    description: str = Field(max_length=2000)

@api.patch(base + '/details', response_model=s.OK[s.ProjectOut])
def edit_details(body: ProjectDetails, p=W, db=D):
    ts.lock(db)
    db.refresh(p)
    if p.archived: ts.conflict('归档项目只读。')
    p.name = body.name
    p.profile = {**(p.profile or {}), 'description': body.description}
    db.commit()
    return ok(p)

@api.delete(base)
def delete_empty_project(p=W, db=D):
    # No cascade: block even for non-run resources, including future scoped tables.
    ts.lock(db)
    db.refresh(p)
    if p.archived: ts.conflict('归档项目只读。')
    for table in m.Base.metadata.tables.values():
        if 'project_id' in table.c and db.scalar(select(table.c.id).where(table.c.project_id == p.id).limit(1)):
            ts.conflict('此项目有关联资源或评测记录，不能删除。可以归档项目，保留全部历史。')
    from app.evaluation.judge_settings import SECRETS
    revision = (p.judge_settings or {}).get('revision')
    db.delete(p)
    db.commit()
    SECRETS.pop(revision, None)
    return ok(True)
