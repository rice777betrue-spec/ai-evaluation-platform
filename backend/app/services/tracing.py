from sqlalchemy import select, or_, case, func, literal, String
from app import models as m
from app.repositories.scoped import one, rows


def query(db, pid, q, state, session, offset,experiment='',version='',day='',*,review=None):
    t,c,r,tr=m.TurnResult,m.CaseResult,m.Run,m.TraceRow
    sid=case((r.snapshot['kind'].as_string()=='instant',r.snapshot['conversation'].as_string()),else_=c.id)
    cases=func.json_each(r.snapshot,'$.cases').table_valued('value').alias('item')
    path=literal('$.turns[')+(t.turn_id-1).cast(String)+']'
    batch_input=select(func.json_extract(cases.c.value,path)).select_from(cases).where(func.json_extract(cases.c.value,'$.id')==c.case_id).correlate(r,t,c).limit(1).scalar_subquery()
    question=func.coalesce(r.snapshot['request']['input'].as_string(),batch_input,func.json_extract(r.snapshot,literal('$.case')+func.substr(path,2)))
    st=(select(question.label('input'),t.duration_ms,r.snapshot['target']['name'].as_string().label('target'),t.id,t.turn_id,t.execution,t.evidence,t.source,c.assessment,r.id.label('run_id'),r.created_at,tr.id.label('trace_id'),sid.label('session'))
        .join(c,c.id==t.case_result_id).join(r,r.id==c.run_id).outerjoin(tr,tr.turn_result_id==t.id).where(t.project_id==pid))
    if review is not None:
        st=st.where(r.id==review[0], t.id==review[1], r.lifecycle=='completed', r.project_id==pid, c.project_id==pid)
    if q: st=st.where(or_(*[col.contains(q,autoescape=True) for col in (question,t.id,r.id,tr.id,t.output,r.snapshot['target']['name'].as_string())]))
    if experiment: st=st.where(r.id==one(db,m.Experiment,pid,experiment).run_id)
    if version: st=st.where(r.snapshot['dataset_version_id'].as_string()==version)
    if day: st=st.where(func.date(r.created_at)==day)
    if state: st=st.where(or_(t.execution==state,t.evidence==state))
    if session: st=st.where(sid==session)
    return [dict(x) for x in db.execute(st.order_by(r.created_at.desc(),t.turn_id,t.id).limit(50).offset(offset)).mappings()]


def detail(db,pid,tid):
    t=one(db,m.TurnResult,pid,tid); c=one(db,m.CaseResult,pid,t.case_result_id); r=one(db,m.Run,pid,c.run_id); snap=r.snapshot
    instant=snap.get('kind')=='instant'; pool=snap.get('cases') or [snap.get('case',{})]; turns=next((v['turns'] for v in pool if v.get('id')==(c.case_id or c.id)),[])
    question=snap['request'].get('input') if instant else (turns[t.turn_id-1] if 0<t.turn_id<=len(turns) else None)
    traces=rows(db,m.TraceRow,pid,turn_result_id=tid)
    from app.adapters.xiyue.provenance import REPORT_FIELDS
    extension=(t.extensions or {}).get('xiyue',{})
    return dict(case_result_id=c.id,turn_id=t.turn_id,lifecycle=r.lifecycle,extensions={'xiyue':{k:v for k,v in extension.items() if k in REPORT_FIELDS}},target=snap.get('target'),id=t.id,run_id=r.id,session=snap.get('conversation') if instant else c.id,input=question,output=t.output,execution=t.execution,error=t.error,evidence=t.evidence,source=t.source,duration_ms=t.duration_ms,assessment=c.assessment,spans=rows(db,m.SpanRow,pid,trace_id=traces[0].id) if traces else [],scores=rows(db,m.MetricResult,pid,turn_result_id=tid))

