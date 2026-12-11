from typing import Literal
from pydantic import Field
from fastapi import APIRouter, HTTPException
from app import models as m
from app.schemas import Named, Body, Id, Task
from app.api.routes import P, W, D, ok, base
from app.repositories.scoped import add, one, rows
from app.services import tasks as ts
from app.services.reports import fields, report, read_snapshot
from app.adapters.xiyue.provenance import is_product, comparison_facts

router = APIRouter(prefix="/api/v1" + base, tags=["实验与评测报告"])
Variable = Literal["model", "prompt", "inference", "business"]


class Definition(Named):
    business_version: str | None = Field(None, max_length=128)


class Historical(Definition):
    run_id: Id
    variable: Variable


class Arm(Definition):
    target_id: Id
    prompt_version_id: Id | None = None
    inference: dict[str, int | float] = Field(default_factory=dict)


class Pair(Body):
    client_key: str = Field(min_length=1, max_length=128)
    dataset_version_id: Id
    metric_version_ids: list[Id] = Field(min_length=1, max_length=32)
    variable: Variable
    a: Arm
    b: Arm


def info(e):
    return fields(e, "id name run_id variable business_version arm created_at")


@router.get("/experiments")
def experiments(p=P, db=D):
    from sqlalchemy import select
    from collections import defaultdict

    read_snapshot(db)
    experiments = rows(db, m.Experiment, p.id, order=m.Experiment.created_at.desc())
    group = defaultdict(list)
    ids = select(m.Experiment.run_id).filter_by(project_id=p.id)
    for row in db.execute(
        select(m.CaseResult.run_id, m.CaseResult.execution, m.CaseResult.assessment)
        .filter_by(project_id=p.id)
        .where(m.CaseResult.run_id.in_(ids))
    ):
        group[row.run_id].append(row)
    return ok(
        [
            dict(
                **info(e),
                stats=e.frozen["stats"] if e.frozen else ts.stats(group[e.run_id]),
            )
            for e in experiments
        ]
    )


@router.post("/experiments", status_code=201)
def create_experiment(body: Historical, p=W, db=D):
    ts.lock(db)
    r = one(db, m.Run, p.id, body.run_id)
    if r.lifecycle not in ts.TERMINAL:
        ts.conflict("只能关联已结束的历史任务")
    e = add(db, m.Experiment, p.id, **body.model_dump(), frozen=report(db, p.id, r.id))
    db.commit()
    return ok(info(e))


@router.post("/experiment-pairs", status_code=201)
def pair(body: Pair, p=W, db=D):
    from app.services.resident_connections import prepare
    if not rows(db,m.Experiment,p.id,pair_key=body.client_key):
        for tid in {body.a.target_id,body.b.target_id}: prepare(db,p.id,tid)
    ts.lock(db)
    sig = ts.digest(body.model_dump())
    prior = rows(
        db, m.Experiment, p.id, pair_key=body.client_key, order=m.Experiment.arm
    )
    if prior:
        if prior[0].signature != sig:
            ts.conflict("请求键已用于其他实验")
        return ok([info(e) for e in prior])
    if len(set(body.metric_version_ids)) != len(body.metric_version_ids):
        raise HTTPException(422, "指标版本重复")
    pair = []
    for arm, side in [("A", body.a), ("B", body.b)]:
        if (
            side.inference.get("temperature", 0) < 0
            or set(side.inference) - {"temperature", "max_tokens"}
            or (
                "max_tokens" in side.inference
                and (
                    type(side.inference["max_tokens"]) != int
                    or side.inference["max_tokens"] < 1
                )
            )
        ):
            raise HTTPException(422, "无效推理参数")
        task = Task(
            client_key=m.new_id(),
            target_id=side.target_id,
            prompt_version_id=side.prompt_version_id,
            dataset_version_id=body.dataset_version_id,
            metric_version_ids=body.metric_version_ids,
            config={"inference": side.inference} if side.inference else {},
        )
        r = ts.enqueue(db, p.id, task, commit=False)
        pair.append(
            info(
                add(
                    db,
                    m.Experiment,
                    p.id,
                    name=side.name,
                    business_version=side.business_version,
                    variable=body.variable,
                    arm=arm,
                    pair_key=body.client_key,
                    signature=sig,
                    run_id=r.id,
                )
            )
        )
    db.commit()
    return ok(pair)


class Rerun(Body):
    client_key: str = Field(min_length=1,max_length=128)

@router.post('/experiments/{eid}/repeat',status_code=201)
def repeat_experiment(eid:str,body:Rerun,p=W,db=D):
    if not rows(db,m.Experiment,p.id,pair_key=body.client_key):
        from app.services.resident_connections import prepare
        old=one(db,m.Experiment,p.id,eid); prior_run=one(db,m.Run,p.id,old.run_id)
        prepare(db,p.id,prior_run.target_id)
    ts.lock(db)
    e=one(db,m.Experiment,p.id,eid);r=one(db,m.Run,p.id,e.run_id)
    sig=ts.digest({'repeat_experiment':eid})
    prior=rows(db,m.Experiment,p.id,pair_key=body.client_key)
    if prior:
        if prior[0].signature!=sig:ts.conflict('实验请求键冲突')
        return ok(info(prior[0]))
    snap=r.snapshot
    if r.lifecycle!='completed' or not snap.get('dataset_version_id') or r.execution!='succeeded':ts.conflict('仅支持已知执行成功的已完成数据集实验')
    req=snap['request'];pv=req.get('prompt_version_id');cfg=dict(req.get('config',{}))
    if pv:cfg.pop('system_prompt',None)
    task=Task(target_id=r.target_id,dataset_version_id=snap['dataset_version_id'],case_ids=[c['id'] for c in snap['cases']],metric_version_ids=req['metric_version_ids'],prompt_version_id=pv,config=cfg,timeout_ms=req['timeout_ms'],require_trace=req['require_trace'],client_key=m.new_id())
    new=ts.enqueue(db,p.id,task,parent=r.id,commit=False)
    item=add(db,m.Experiment,p.id,name=e.name[:114]+' · 复跑',run_id=new.id,variable=e.variable,business_version=e.business_version,pair_key=body.client_key,signature=sig,arm='repeat')
    db.commit();return ok(info(item))


def quality_transition(left, right):
    sides = (left, right)
    if all(
        c and c["execution"] == "succeeded" and c["assessment"] in ("passed", "failed")
        for c in sides
    ):
        return "_".join(c["assessment"] for c in sides)
    return "other"


def comparison(db, pid, left, right):
    if left == right:
        raise HTTPException(422, "请选择两个不同实验")
    read_snapshot(db)
    ex = [one(db, m.Experiment, pid, i) for i in (left, right)]
    a, b = [e.frozen or report(db, pid, e.run_id) for e in ex]
    return compare_reports(ex,a,b)


def compare_reports(ex,a,b):
    checks = []

    def controls(r, e):
        s = r["snapshot"]
        req = s.get("request", {})
        cfg = req.get("config", {})
        ms = sorted(s.get("metrics", []), key=lambda v: v.get("version_id", ""))
        t = s.get("target", {})
        caps = t.get("capabilities", {})
        return {
            "入口类型": caps.get("mode"),
            "数据集版本": s.get("dataset_version_id"),
            "用例与初始输入": sorted(s.get("cases", []), key=lambda c: c["id"]),
            "指标版本": [v.get("version_id") for v in ms],
            "裁判与材料策略": [
                [v.get("judge_config") for v in ms],
                s.get("material_policy"),
            ],
            "执行条件": [
                s.get("kind"),
                s.get("history"),
                s.get("require_case_isolation", s.get("kind") == "batch"),
                req.get("timeout_ms"),
                req.get("require_trace"),
                s.get("implementation_version"),
                s.get("adapter_spec_version"),
            ],
            "初始隔离": bool(
                s.get("kind") == "batch"
                and caps.get("isolated_sessions")
                and s.get("require_case_isolation", True)
            ),
            "model": [t.get("id"), t.get("adapter")],
            "prompt": [s.get("prompt"), cfg.get("system_prompt")],
            "inference": cfg.get("inference", {}),
            "business": e.business_version,
        }

    x, y = controls(a, ex[0]), controls(b, ex[1])
    var = ex[0].variable
    warnings = []
    real_pair = all(is_product(r) for r in (a,b))
    if real_pair:
        try:
            xf,yf=(comparison_facts(r, needs_generation=var in ('model','prompt','inference')) for r in (a,b))
            x.update(xf); y.update(yf)
        except (ValueError, KeyError, TypeError):
            warnings.append('缺少实装制品、有效配置或对应回合的执行证据，仅供探索')
    elif is_product(a) or is_product(b) or a['run'].get('source') != b['run'].get('source'):
        warnings.append('评测来源不同，不可归因或合并统计')
    if ex[1].variable != var:
        warnings.append("声明的实验变量不同")
    for k in x:
        same = x[k] == y[k]
        checks.append(dict(field=k, same=same, variable=k == var))
        if not same and k != var:
            warnings.append(k + "不一致")
    if (
        not x["数据集版本"]
        or not y["数据集版本"]
        or not x["初始隔离"]
        or not y["初始隔离"]
    ):
        warnings.append("缺少相同数据与初始隔离证据")
    if not x["指标版本"] or not y["指标版本"]:
        warnings.append("缺少评分指标")
    if x[var] == y[var]:
        warnings.append("未观测到所选变量变化")
    if not real_pair and (var == "business" or any(
        r["snapshot"].get("target", {}).get("capabilities", {}).get("mode")
        == "business"
        for r in (a, b)
    )):
        warnings.append("业务版本为声明值，未核验实际部署版本")
    if any(r["run"]["lifecycle"] not in ts.TERMINAL for r in (a, b)):
        warnings.append("任务尚未结束")

    def index(r):
        return {c["case_id"] or c["id"]: c for c in r["cases"]}

    aa, bb = index(a), index(b)
    diff = []
    for k in sorted(aa.keys() | bb.keys()):
        l, h = aa.get(k), bb.get(k)
        diff.append(
            dict(
                key=k,
                left=l,
                right=h,
                transition=quality_transition(l, h),
                states=[
                    (
                        c["assessment"]
                        if c["execution"] == "succeeded"
                        else "execution:" + c["execution"]
                    )
                    if c
                    else "unmatched"
                    for c in (l, h)
                ],
            )
        )
    if not any(row["transition"] != "other" for row in diff):
        warnings.append("没有两侧均已评分的配对用例")
    from app.services.analytics import latency,capability_stats
    return dict(
        timing={'left':latency(a['cases']),'right':latency(b['cases'])},
        capabilities={'left':capability_stats(a),'right':capability_stats(b)},
        comparable=not [w for w in warnings if w!='未观测到所选变量变化'],
        kind="comparison",
        baseline=info(ex[0]),
        candidate=info(ex[1]),
        left=a,
        right=b,
        checks=checks,
        warnings=warnings,
        attributable=not warnings,
        rows=diff,
    )


@router.get("/comparisons/{left}/{right}")
def compare(left: str, right: str, p=P, db=D):
    return ok(comparison(db, p.id, left, right))


@router.get('/overview/trend/{baseline_id}')
def historical_trend(baseline_id:str,p=P,db=D):
    """Summaries only: baseline and up to seven recent observations, not a multi-arm experiment."""
    from sqlalchemy import select
    read_snapshot(db)
    base_exp=one(db,m.Experiment,p.id,baseline_id)
    baseline=base_exp.frozen or report(db,p.id,base_exp.run_id)
    recent=db.scalars(select(m.Experiment.id).filter_by(project_id=p.id).where(m.Experiment.id!=baseline_id)
                      .order_by(m.Experiment.created_at.desc(),m.Experiment.id.desc()).limit(7)).all()
    points=[]
    for eid in [baseline_id,*recent]:
        exp=base_exp if eid==baseline_id else one(db,m.Experiment,p.id,eid)
        result=baseline if eid==baseline_id else exp.frozen or report(db,p.id,exp.run_id)
        audit=compare_reports([base_exp,exp],baseline,result)
        # Identical configurations are valid repeated observations, not causal A/B evidence.
        reasons=[w for w in audit['warnings'] if w!='未观测到所选变量变化']
        scores={} if reasons else {k:dict(kind=v['kind'],number=v['version']['number'],mean=v['mean'],
            passed=v['states'].get('passed',0),valid=v['states'].get('passed',0)+v['states'].get('failed',0)) for k,v in result['metrics'].items()}
        from app.services.analytics import latency
        points.append(dict(id=eid,name=exp.name,created_at=exp.created_at,reasons=reasons,metrics=scores,stats=result['stats'] if not reasons else None,timing=latency(result['cases']) if not reasons else None))
    return ok(sorted(points,key=lambda x:(x['created_at'],x['id'])))
