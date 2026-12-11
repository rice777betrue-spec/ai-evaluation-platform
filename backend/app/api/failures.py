from typing import Literal
from pydantic import Field
from app.schemas import Body, Id, Task
from app import models as m
from app.api.routes import D, P, W, ok
from fastapi import APIRouter
from app.api.routes import base

router = APIRouter(prefix="/api/v1" + base, tags=["失败案例"])
from app.repositories.scoped import add, one, rows
from app.services.reports import report, fields
from app.services import tasks as ts
from app.core.limits import MAX_CASES


class Capture(Body):
    result_id: Id
    source: Literal["scoring", "manual"] = "scoring"
    reason: str = Field("", max_length=2000)


class Update(Body):
    state: Literal["pending", "verifying", "fixed"]
    hypothesis: str = Field("", max_length=2000)
    verified_cause: str = Field("", max_length=2000)
    verification: str = Field("", max_length=2000)


class PublishRegression(Body):
    dataset_id: Id
    base_number: int = Field(ge=0)


class RunRegression(Body):
    client_key: str = Field(min_length=1, max_length=128)
    target_id: Id | None = None
    prompt_version_id: Id | None = None
    inference: dict[str, int | float] | None = None


def info(f):
    return dict(
        **fields(
            f,
            "id result_id regression_case_id state hypothesis verified_cause verification created_at",
        ),
        name=f.original["case"]["plan"].get("name") or "未命名用例",
        run_id=f.original["run_id"],
        source=f.original.get("capture",{}).get("source","scoring"),
        reason=f.original.get("capture",{}).get("reason",""),
    )


@router.get("/failures")
def failures(p=P, db=D):
    return ok(
        [
            info(f)
            for f in rows(
                db, m.FailureCase, p.id, order=m.FailureCase.created_at.desc()
            )
        ]
    )


@router.post("/failures", status_code=201)
def capture(body: Capture, p=W, db=D):
    ts.lock(db)
    c = one(db, m.CaseResult, p.id, body.result_id)
    old = rows(db, m.FailureCase, p.id, result_id=c.id)
    if old:
        return ok(info(old[0]))
    r = report(db, p.id, c.run_id)
    if r['run']['lifecycle'] not in ts.TERMINAL:
        ts.conflict('请先等待任务结束')
    if body.source=='scoring' and (c.execution!='succeeded' or c.assessment!='failed'):
        ts.conflict('自动评分失败仅适用于已有明确失败评分；其他问题请人工标记')
    if body.source=='manual' and not body.reason.strip():
        ts.conflict('人工标记需要填写问题原因，不会改变原评分')
    case = next(x for x in r['cases'] if x['id']==c.id)
    context=[]
    if r['snapshot'].get('kind')=='instant':
        # Inputs and real replies are frozen as evidence, never turned into expected answers.
        cursor=r; seen=set()
        while cursor['run']['id'] not in seen:
            seen.add(cursor['run']['id'])
            context.insert(0,dict(run_id=cursor['run']['id'],input=cursor['snapshot']['request'].get('input'),turns=cursor['cases'][0]['turns']))
            previous=cursor['snapshot'].get('previous')
            if not previous: break
            cursor=report(db,p.id,previous)
        case=dict(case,turns=[t for point in context for t in point['turns']],plan={**case['plan'],'turns':r['snapshot']['history'],'references':[None]*len(r['snapshot']['history'])})
    snap = {k: v for k, v in r["snapshot"].items() if k not in ("case", "cases")}
    f = add(
        db,
        m.FailureCase,
        p.id,
        result_id=c.id,
        state="pending",
        verified_cause="",
        hypothesis="",
        verification="",
        original=dict(run_id=c.run_id, snapshot=snap, case=case, context=context, capture={'source':body.source,'reason':body.reason.strip()}),
    )
    db.commit()
    return ok(info(f))


@router.get("/failures/{fid}")
def detail(fid: str, p=P, db=D):
    f = one(db, m.FailureCase, p.id, fid)
    runs = []
    for rr in rows(
        db, m.Regression, p.id, failure_id=fid, order=m.Regression.created_at
    ):
        runs.append(report(db, p.id, rr.run_id))
    return ok(
        dict(
            **info(f),
            original=f.original,
            experiments=[
                fields(e, "id name")
                for e in rows(db, m.Experiment, p.id, run_id=f.original["run_id"])
            ],
            regressions=runs,
        )
    )


@router.patch("/failures/{fid}")
def update(fid: str, body: Update, p=W, db=D):
    ts.lock(db)
    f = one(db, m.FailureCase, p.id, fid)
    if body.verified_cause.strip() and not body.verification.strip():
        ts.conflict("已验证根因需要核验证据")
    if body.state == "fixed":
        history = rows(
            db, m.Regression, p.id, failure_id=fid, order=m.Regression.created_at
        )
        last = one(db, m.Run, p.id, history[-1].run_id) if history else None
        if not last or (last.lifecycle, last.execution, last.assessment) != (
            "completed",
            "succeeded",
            "passed",
        ):
            ts.conflict("标记已修复前需要最近一次手动回归通过")
    for k, v in body.model_dump().items():
        setattr(f, k, v)
    db.commit()
    return ok(info(f))


@router.post("/failures/{fid}/publish", status_code=201)
def publish(fid: str, body: PublishRegression, p=W, db=D):
    ts.lock(db)
    f = one(db, m.FailureCase, p.id, fid)
    one(db, m.Dataset, p.id, body.dataset_id)
    if f.regression_case_id:
        case = one(db, m.TestCase, p.id, f.regression_case_id)
        v = one(db, m.DatasetVersion, p.id, case.version_id)
        if v.dataset_id != body.dataset_id:
            ts.conflict("该案例已加入其他回归集")
        return ok(dict(case_id=case.id, version_id=v.id, number=v.number))
    versions = rows(
        db,
        m.DatasetVersion,
        p.id,
        dataset_id=body.dataset_id,
        order=m.DatasetVersion.number.desc(),
    )
    n = versions[0].number if versions else 0
    if n != body.base_number:
        ts.conflict("数据集版本已变化，请刷新")
    old = rows(db, m.TestCase, p.id, version_id=versions[0].id) if versions else []
    plan = f.original.get("regression_plan") or f.original["case"]["plan"]
    if not plan.get("turns") or len(old) >= MAX_CASES:
        ts.conflict("缺少可回放的输入，或超过数据集上限")
    v = add(db, m.DatasetVersion, p.id, dataset_id=body.dataset_id, number=n + 1)
    for c in old:
        add(db, m.TestCase, p.id, version_id=v.id, **fields(c, "name turns references category spec"))
    case = add(
        db,
        m.TestCase,
        p.id,
        version_id=v.id,
        name=plan.get("name") or "回归用例",
        turns=plan["turns"],
        references=plan.get("references"),
        category=plan.get("category"),
        spec=plan.get("spec"),
    )
    f.regression_case_id = case.id
    db.commit()
    return ok(dict(case_id=case.id, version_id=v.id, number=v.number))


@router.post("/failures/{fid}/regressions", status_code=202)
def regress(fid: str, body: RunRegression, p=W, db=D):
    ts.lock(db)
    f = one(db, m.FailureCase, p.id, fid)
    sig = ts.digest(body.model_dump())
    prior = rows(db, m.Regression, p.id, failure_id=fid, client_key=body.client_key)
    if prior:
        if prior[0].signature != sig:
            ts.conflict("请求键冲突")
        return ok(dict(run_id=prior[0].run_id))
    if not f.regression_case_id:
        ts.conflict("请先发布回归集新版本")
    case = one(db, m.TestCase, p.id, f.regression_case_id)
    snap = f.original["snapshot"]
    req = snap.get("request", {})
    cfg = dict(req.get("config", {}))
    pv = body.prompt_version_id or req.get("prompt_version_id")
    if pv:
        cfg.pop("system_prompt", None)
    if body.inference is not None:
        cfg["inference"] = body.inference
    metric_ids = [v["version_id"] for v in snap.get("metrics", [])]
    metric_ids += [
        s["metric_version_id"]
        for t in f.original["case"]["turns"]
        for s in t["scores"]
        if s["metric_version_id"] not in metric_ids
    ]
    curated=(f.original.get('regression_plan') or {}).get('spec') or {}
    if curated.get('metric_version_ids'): metric_ids=curated['metric_version_ids']
    metric_ids = list(dict.fromkeys(metric_ids))
    if not metric_ids:
        ts.conflict("无可追溯的评分版本")
    task = Task(
        client_key=m.new_id(),
        target_id=body.target_id or snap["target"]["id"],
        prompt_version_id=pv,
        config=cfg,
        dataset_version_id=case.version_id,
        case_ids=[case.id],
        metric_version_ids=metric_ids,
        timeout_ms=req.get("timeout_ms", 1000),
        require_trace=req.get("require_trace", False),
    )
    run = ts.enqueue(db, p.id, task, parent=f.original["run_id"], commit=False)
    add(
        db,
        m.Regression,
        p.id,
        failure_id=fid,
        client_key=body.client_key,
        signature=sig,
        run_id=run.id,
    )
    f.state = "verifying"
    db.commit()
    return ok(dict(run_id=run.id))


from app.schemas import CaseIn
@router.put('/failures/{fid}/regression-plan')
def regression_plan(fid: str, body: CaseIn, p=W, db=D):
    ts.lock(db); f=one(db,m.FailureCase,p.id,fid)
    if f.regression_case_id: ts.conflict('此回归用例已经发布；请在数据集页面编辑新版本')
    if body.turns!=f.original['case']['plan'].get('turns'):
        ts.conflict('必须保留原问题与完整前置对话；修改问题请创建其他用例')
    for mid in (body.spec.metric_version_ids if body.spec else []): one(db,m.MetricVersion,p.id,mid)
    f.original={**f.original,'regression_plan':body.model_dump()}
    db.commit();return ok(info(f))
