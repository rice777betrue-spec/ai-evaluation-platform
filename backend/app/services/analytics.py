"""Read-only aggregates with explicit sample counts and missing values."""
from collections import defaultdict,Counter
from datetime import datetime,timedelta,timezone
from sqlalchemy import select,func
from app import models as m
from app.services.tasks import stats,TERMINAL
from app.repositories.scoped import one


def bucket(run):
    if run.source!='real': return run.source
    return run.snapshot.get('target',{}).get('adapter','unverified')


def latency(cases):
    durations=[]; nodes=defaultdict(list)
    for c in cases:
        for turn in c.get('turns',[]):
            if turn.get('execution')!='succeeded': continue
            value=turn.get('duration_ms')
            if isinstance(value,(int,float)) and value>=0: durations.append(value)
            per_turn=defaultdict(list)
            for s in (turn.get('trace') or {}).get('spans',[]):
                per_turn[s['name']].append(s.get('duration_ms'))
            for name,values in per_turn.items():
                if values and all(isinstance(v,(int,float)) and v>=0 for v in values): nodes[name].append(sum(values))
    avg=lambda values: dict(mean_ms=sum(values)/len(values) if values else None,samples=len(values))
    return dict(response=avg(durations),modules={name:avg(v) for name,v in sorted(nodes.items())})


def capability_stats(report):
    from types import SimpleNamespace
    grouped=defaultdict(list)
    for c in report['cases']:
        grouped[c.get('plan',{}).get('category') or '未分类'].append(SimpleNamespace(execution=c['execution'],assessment=c['assessment']))
    return {k:stats(v) for k,v in grouped.items()}


def dashboard(db,pid,days=30,target_id='',scope=''):
    if target_id: one(db,m.Target,pid,target_id)
    q=select(m.Run).where(m.Run.project_id==pid).order_by(m.Run.created_at.desc())
    if days: q=q.where(m.Run.created_at>=(datetime.now(timezone.utc)-timedelta(days=days)).isoformat())
    if target_id: q=q.where(m.Run.target_id==target_id)
    candidates=list(db.scalars(q)); available=list(dict.fromkeys(bucket(r) for r in candidates))
    selected=scope or next((k for k in ('xiyue.business','xiyue.model','mock') if k in available),'xiyue.business')
    runs=[r for r in candidates if bucket(r)==selected]; by_id={r.id:r for r in runs}
    cases=list(db.scalars(select(m.CaseResult).where(m.CaseResult.project_id==pid,m.CaseResult.run_id.in_(by_id)))) if runs else []
    completed=[c for c in cases if by_id[c.run_id].lifecycle in TERMINAL]
    grouped=defaultdict(list)
    for c in completed: grouped[by_id[c.run_id].created_at[:10]].append(c)
    turns=list(db.scalars(select(m.TurnResult).join(m.CaseResult,m.CaseResult.id==m.TurnResult.case_result_id).where(m.CaseResult.run_id.in_(by_id),m.TurnResult.project_id==pid))) if runs else []
    durations=[t.duration_ms for t in turns if t.execution=='succeeded' and t.duration_ms is not None]
    case_run={c.id:c.run_id for c in cases}
    by_day=defaultdict(list)
    for t in turns:
        if t.execution=='succeeded' and t.duration_ms is not None:
            by_day[by_id[case_run[t.case_result_id]].created_at[:10]].append(t.duration_ms)
    v=m.DatasetVersion; tc=m.TestCase
    latest=select(v.dataset_id,func.max(v.number).label('n')).filter_by(project_id=pid).group_by(v.dataset_id).subquery()
    count=db.scalar(select(func.count(tc.id)).join(v,v.id==tc.version_id).join(latest,(v.dataset_id==latest.c.dataset_id)&(v.number==latest.c.n)).where(tc.project_id==pid))
    unresolved=db.scalar(select(func.count(m.FailureCase.id)).where(m.FailureCase.project_id==pid,m.FailureCase.state!='fixed',m.FailureCase.result_id.in_([c.id for c in cases]))) if cases else 0
    names={d.id:d.name for d in db.scalars(select(m.Dataset).where(m.Dataset.project_id==pid))}
    tasks=[]
    for r in runs:
        cs=[c for c in cases if c.run_id==r.id]; progress=stats(cs); snap=r.snapshot
        tasks.append(dict(id=r.id,name=(names.get(snap.get('dataset_id'),'数据集评测') if snap.get('kind')=='batch' else (snap.get('request',{}).get('input') or '即时评测')[:60]),target=snap.get('target',{}).get('name','历史对象'),lifecycle=r.lifecycle,assessment=r.assessment,created_at=r.created_at,progress=progress))
    active=[t for t in tasks if t['lifecycle'] not in TERMINAL]
    recent=[t for t in tasks if t['lifecycle'] in TERMINAL][:8]
    trend=[dict(day=day,**stats(cs),mean_response_ms=sum(by_day[day])/len(by_day[day]) if by_day[day] else None,response_samples=len(by_day[day])) for day,cs in sorted(grouped.items())]
    return dict(scope=selected,available_scopes=available,days=days,published_cases=count,unresolved=unresolved,quality=stats(completed),mean_response_ms=sum(durations)/len(durations) if durations else None,response_samples=len(durations),active_count=len(active),active=active,recent=recent,trend=trend)
