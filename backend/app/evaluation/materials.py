"""Freeze authorized local evidence once, before scoring. Do not replay an adapter on rescore."""
from sqlalchemy import select
from app import models as m

def freeze(db,pid,crid,snap,case,index,q,response,trace):
    policy=snap.get('material_policy',{}); refs=case.get('references') or []
    bundle={'reference':refs[index-1] if index<=len(refs) else None}
    if policy.get('allow_evidence') and trace:
        # Only observation fields explicitly permitted for judging; no raw config or IO blobs.
        bundle['evidence']=[dict(name=s.name,state=s.state,source=str(trace.source),evidence=s.evidence) for s in trace.spans if s.evidence=='observed' and s.state!='unknown']
    if policy.get('allow_history'):
        t,c,r=m.TurnResult,m.CaseResult,m.Run
        st=select(t,r).join(c,c.id==t.case_result_id).join(r,r.id==c.run_id).where(t.project_id==pid,t.turn_id<index,t.execution=='succeeded')
        st=st.where(r.snapshot['conversation'].as_string()==snap['conversation'],r.snapshot['kind'].as_string()=='instant') if snap['kind']=='instant' else st.where(c.id==crid)
        bundle['history']=[dict(turn=turn.turn_id,input=run.snapshot['request']['input'] if snap['kind']=='instant' else case['turns'][turn.turn_id-1],output=turn.output) for turn,run in db.execute(st.order_by(t.turn_id))]
    return bundle
