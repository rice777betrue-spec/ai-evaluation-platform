from hashlib import sha256
from secrets import token_urlsafe
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, text
from app.core.db import session
from app import models as m, schemas as s
from app.adapters.registry import registry
from app.repositories.scoped import add, one, rows, next_number
from app.services.runs import capabilities, case_detail
from app.services import tasks as ts
import time

api = APIRouter(
    prefix="/api/v1",
    responses={n: {"model": s.Failure} for n in (401, 404, 409, 422, 500)},
)
D = Depends(session)
bearer = HTTPBearer(auto_error=False)


def ok(value):
    return {"data": value, "error": None}


def principal(auth: HTTPAuthorizationCredentials | None = Depends(bearer), db=D):
    if not auth:
        raise HTTPException(
            401, "Project token required", headers={"WWW-Authenticate": "Bearer"}
        )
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
    return ok({"status": "ok", "api": "v1"})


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
        with registry.lease(target.adapter) as adapter:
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


@api.post(base + "/targets", status_code=201, response_model=s.OK[s.TargetOut])
def create_target(body: s.TargetIn, p=W, db=D):
    if body.adapter not in registry.factories:
        raise HTTPException(422, "Unknown adapter")
    row = add(db, m.Target, p.id, **body.model_dump())
    db.commit()
    return ok(row)


@api.get(base + "/targets", response_model=s.OK[list[s.TargetOut]])
def targets(p=P, db=D):
    return ok(rows(db, m.Target, p.id))


@api.get(base + "/targets/{ident}/capabilities", response_model=s.OK[dict])
def target_capabilities(ident: str, p=P, db=D):
    target = one(db, m.Target, p.id, ident)
    with registry.lease(target.adapter) as adapter:
        return ok(capabilities(adapter))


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
def submit(body: s.Submit, p=W, db=D):
    ts.lock(db); db.refresh(p)
    if p.archived: ts.conflict("Project is archived")
    run=ts.enqueue(db,p.id,ts.legacy_body(db,p.id,body),legacy=True,legacy_isolation=body.require_isolation)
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
def task(body:s.Task,p=W,db=D):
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
    return ok(ts.repeat(db,p.id,ident,body))


@api.post(base+'/tasks/{ident}/scores',response_model=s.OK[s.ScoreOut])
def rescore(ident:str,body:s.Rescore,p=W,db=D):
    return ok(ts.rescore(db,p.id,ident,body.metric_version_id))


@api.get(base+'/overview',response_model=s.OK[dict])
def overview(p=P,db=D):
    from collections import Counter
    states=Counter(db.scalars(select(m.Run.lifecycle).filter_by(project_id=p.id)))
    from sqlalchemy import func
    from typing import get_args
    v=m.DatasetVersion; tc=m.TestCase; cr=m.CaseResult
    latest=select(v.dataset_id,func.max(v.number).label('n')).filter_by(project_id=p.id).group_by(v.dataset_id).subquery()
    count=db.scalar(select(func.count(tc.id)).join(v,v.id==tc.version_id).join(latest,(v.dataset_id==latest.c.dataset_id)&(v.number==latest.c.n)).where(tc.project_id==p.id))
    unresolved=db.scalar(select(func.count(m.FailureCase.id)).filter_by(project_id=p.id).where(m.FailureCase.state!='fixed'))
    results=db.execute(select(cr.run_id,cr.execution,cr.assessment,tc.category).outerjoin(tc,(cr.case_id==tc.id)&(tc.project_id==p.id)).where(cr.project_id==p.id)).all()
    latest_run=db.scalar(select(m.Run.id).filter_by(project_id=p.id,lifecycle='completed').order_by(m.Run.created_at.desc(),m.Run.id.desc()).limit(1))
    return ok(dict(tasks=sum(states.values()),states=states,published_cases=count,unresolved=unresolved,
        latest=ts.stats([r for r in results if r.run_id==latest_run]),
        capabilities={k:ts.stats([r for r in results if r.category==k]) for k in get_args(s.Category)},
        uncategorized=sum(r.category is None for r in results),**ts.stats(results)))


@api.get(base+'/targets/{ident}/health',response_model=s.OK[dict])
def target_health(ident:str,p=P,db=D):
    t=one(db,m.Target,p.id,ident)
    with registry.lease(t.adapter) as adapter:
        return ok(dict(healthy=adapter.health_check(),source=adapter.get_capabilities().source))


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

@api.get(base+'/trace-search')
def trace_search(q:str=Query('',max_length=150),state:str='',session:str='',offset:int=Query(0,ge=0),experiment:str='',version:str=Query('',max_length=64),day:str=Query('',pattern=r'^$|^[0-9]{4}-[0-9]{2}-[0-9]{2}$'),p=P,db=D):
    return ok(tracing.query(db,p.id,q,state,session,offset,experiment,version,day))

@api.get(base+'/trace-turns/{tid}')
def trace_turn(tid:str,p=P,db=D):
    return ok(tracing.detail(db,p.id,tid))
