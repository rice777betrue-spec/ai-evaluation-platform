"""Durable plans and short SQLite write units. No adapter dispatch in submission."""
from hashlib import sha256
import json
from types import SimpleNamespace
from collections import Counter
from fastapi import HTTPException
from sqlalchemy import func, select, text
from app import models as m
from app.adapters.contract import VERSION
from app.adapters.registry import registry, PRODUCT_KEYS
from app.core.limits import QUEUE_LIMIT, MAX_CASES
from app.repositories.scoped import add, one, rows
from app.services.runs import capabilities
from app.evaluation.judge_settings import settings
from app.evaluation.providers import evaluate, snapshot
from app.evaluation.rules import aggregate
from app.schemas import Rule, Task

ACTIVE = ('queued','running','pausing','stopping','paused')
TERMINAL = ('completed','failed','stopped','interrupted')


def lock(db):
    # Python sqlite legacy mode does not start a transaction for auth SELECTs.
    db.execute(text('BEGIN IMMEDIATE'))


def conflict(message):
    raise HTTPException(409, message)


def stats(results):
    e = Counter(x.execution for x in results)
    a = Counter(x.assessment for x in results if x.execution == 'succeeded')
    n, valid = sum(e.values()), a['passed'] + a['failed']
    return dict(planned=n, executed=n-e['pending']-e['running'], pending=e['pending'], not_executed=e['pending'], running=e['running'],
                passed=a['passed'], failed=a['failed'], execution_errors=e['failed']+e['rejected'],
                unknown=e['unknown'], unscored=a['unscored'], judge_unknown=a['judge_unknown'], judging=a['judging'], not_applicable=a['not_applicable'], scoring_error=a['scoring_error'],
                insufficient_evidence=a['insufficient_evidence'], pass_rate=a['passed']/valid if valid else None,
                coverage=valid/n if n else None)


def digest(payload):
    return sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()


def ensure_active(db,pid):
    if db.scalar(select(m.Project.archived).where(m.Project.id==pid)):
        conflict('Project is archived')


def existing(db,pid,key,signature):
    run=db.scalar(select(m.Run).filter_by(project_id=pid,client_key=key))
    if run and run.request_hash != signature:
        conflict('Idempotency key conflicts with another request')
    return run


def enqueue(db,pid,body, *, parent=None, signature=None, legacy=False, legacy_isolation=False, commit=True):
    # Caller owns an immediate transaction for admission + selection + deduplication.
    payload=body.model_dump(); key=payload.pop('client_key')
    if payload.get('session_mode') is None: payload.pop('session_mode',None)
    if body.session_mode=='single' and body.previous_run_id: conflict('单轮评测不能续接旧会话')
    ensure_active(db,pid)
    target=one(db,m.Target,pid,body.target_id)
    if signature is None:
        if target.adapter in PRODUCT_KEYS:
            # Omitted values select the approved target defaults. An explicit 1000/False
            # can mean a different operation. Deduplicate before reading a mutable binding.
            given=body.model_fields_set
            intent={k:v for k,v in payload.items() if k not in ('timeout_ms','require_trace') or k in given}
            signature=digest(dict(entry='runs' if legacy else 'tasks',request=intent,legacy_isolation=legacy_isolation))
        else:
            signature=digest(payload)
    found=existing(db,pid,key,signature)
    if found: return found
    from app.services.connections import connection
    managed = connection(db,pid,target.id)
    if managed and not managed.enabled: conflict('此评测对象已停用；请到接入管理处理。')
    if db.scalar(select(func.count()).select_from(m.Run).where(m.Run.lifecycle.in_(ACTIVE))) >= QUEUE_LIMIT:
        raise HTTPException(429,'Queue is full')
    pinned=None; product_ledger=None
    with registry.lease_target(pid,target.id,target.adapter) as adapter:
        caps=capabilities(adapter)
        if target.adapter in PRODUCT_KEYS:
            adapter.book.available(); pinned=adapter.b.snapshot(); product_ledger=adapter.book
            if 'timeout_ms' not in body.model_fields_set and adapter.b.suggested_timeout_ms:
                payload['timeout_ms']=adapter.b.suggested_timeout_ms
            if parent and one(db,m.Run,pid,parent).snapshot['target'].get('xiyue') != pinned:
                conflict('小夜灯绑定已变化；请创建新任务，不可当作原版本复跑')
    if not legacy and caps['mode']=='business' and body.config: raise HTTPException(422,'Business configuration is immutable')
    prompt=None
    if body.prompt_version_id:
        if caps['mode']!='model' or not caps['system_prompt'] or 'system_prompt' in body.config: raise HTTPException(422,'Prompt version not supported with this configuration')
        pv=one(db,m.PromptVersion,pid,body.prompt_version_id); prompt=dict(version_id=pv.id,prompt_id=pv.prompt_id,number=pv.number,content=pv.content)
        payload['config']={**body.config,'system_prompt':pv.content}
    metrics=[one(db,m.MetricVersion,pid,x) for x in body.metric_version_ids]
    if pinned and ('require_trace' not in body.model_fields_set or any(v.rule.get('kind')=='behavior' or 'evidence' in v.rule.get('materials',[]) for v in metrics)):
        payload['require_trace']=True
    rid=m.new_id(); version=None; previous=None
    if body.dataset_version_id:
        version=one(db,m.DatasetVersion,pid,body.dataset_version_id)
        choices={c.id:c for c in rows(db,m.TestCase,pid,version_id=version.id)}
        selected=body.case_ids or list(choices)
        if any(k not in choices for k in selected): raise HTTPException(404,'Case not in selected version')
        if not 0<len(selected)<=MAX_CASES: raise HTTPException(422,'Empty or oversized selection')
        cases=[dict(id=k,name=choices[k].name,turns=choices[k].turns,references=choices[k].references,category=choices[k].category,spec=choices[k].spec) for k in selected]
        for c in cases:
            spec=c.get('spec') or {}
            if spec.get('entry','any') not in ('any',caps['mode']):
                raise HTTPException(422,'所选入口与用例适用入口不符：'+c['name'])
            if not set(spec.get('metric_version_ids',[])).issubset(body.metric_version_ids):
                raise HTTPException(422,'请补齐用例要求的指标版本：'+c['name'])
    else:
        if body.previous_run_id:
            previous=one(db,m.Run,pid,body.previous_run_id)
            if (previous.snapshot.get('request',{}).get('session_mode')=='single' or not caps['isolated_sessions']
                or previous.target_id!=target.id or previous.lifecycle!='completed' or previous.execution!='succeeded'
                or previous.snapshot['target'].get('xiyue')!=pinned or previous.snapshot.get('kind')!='instant' or previous.snapshot['request']['config']!=payload['config'] or previous.snapshot.get('prompt')!=prompt):
                conflict('Conversation cannot continue with this target, state or config')
            if db.scalar(select(m.Run.id).filter_by(project_id=pid).where(m.Run.snapshot['previous'].as_string()==previous.id)):
                conflict('This conversation turn already has a successor')
            if product_ledger: product_ledger.require_continuation(previous.id)
        cases=[dict(id=m.new_id(),name='即时评测',turns=[body.input])]
    if pinned:
        from app.services.connections import admission
        admission(db, adapter.b, cases, bool(version))
        from app.adapters.xiyue.protocol import validate_plan
        try: validate_plan(caps,payload['config'],cases)
        except ValueError as exc: raise HTTPException(422,str(exc)) from None
    history=(previous.snapshot['history'] if previous else [])+[body.input] if not version else []
    if len(history)>32: conflict('Conversation limit reached')
    snap=dict(kind='batch' if version else 'instant', parent=parent, previous=previous.id if previous else None,
              conversation=previous.snapshot['conversation'] if previous else rid, history=history,
              api_version='v1', adapter_spec_version=VERSION, implementation_version='DEV-003D',
              target=dict(id=target.id,name=target.name,adapter=target.adapter,capabilities=caps),
              prompt=prompt,request=payload, dataset_version_id=version.id if version else None,
              dataset_version=version.number if version else None,dataset_id=version.dataset_id if version else None,
              cases=cases,metrics=[dict(metric_id=v.metric_id,version_id=v.id,number=v.number,rule=v.rule,judge_config=scoring_config(Rule.model_validate(v.rule),settings(db,pid),bool(pinned))) for v in metrics])
    if pinned:
        snap['target']['xiyue']=pinned; snap['implementation_version']='DEV-004B'
    policy=settings(db,pid);snap['material_policy']={k:bool(policy.get(k)) for k in ('allow_history','allow_evidence')}
    if len(cases)==1: snap['case']=cases[0]
    if legacy:
        snap['require_case_isolation']=bool(pinned) or legacy_isolation or len(cases[0]['turns'])>1
        snap['request']['require_isolation']=legacy_isolation
    run=add(db,m.Run,pid,id=rid,client_key=key,request_hash=signature,lifecycle='queued',target_id=target.id,
            source=caps['source'],snapshot=snap,execution='pending',assessment='not_applicable')
    for c in cases:
        add(db,m.CaseResult,pid,id=c['id'] if not version else m.new_id(),run_id=rid,case_id=c['id'] if version else None,
            execution='pending',assessment='not_applicable')
    if commit: db.commit()
    return run


def legacy_body(db,pid,body,request_key=None):
    product=one(db,m.Target,pid,body.target_id).adapter in PRODUCT_KEYS
    if product and (not request_key or not request_key.strip()):
        raise HTTPException(422,'真实产品提交 /runs 必须提供 Idempotency-Key；重试须沿用原键。')
    c=one(db,m.TestCase,pid,body.case_id)
    excluded={'case_id','require_isolation'}
    excluded.update({'timeout_ms','require_trace'}-body.model_fields_set)
    return Task(client_key=request_key if product else m.new_id(),dataset_version_id=c.version_id,case_ids=[c.id],**body.model_dump(exclude=excluded))


def transition(db,pid,rid,action):
    lock(db); r=one(db,m.Run,pid,rid)
    allowed={'pause':{'queued':'paused','running':'pausing'},'resume':{'paused':'queued'},
             'stop':{'paused':'stopped','queued':'stopped','running':'stopping','pausing':'stopping'}}
    dest=allowed.get(action,{}).get(r.lifecycle)
    if not dest: conflict('Action not valid in '+r.lifecycle)
    r.lifecycle=dest
    if dest=='stopped': r.execution='stopped'
    db.commit(); return r


def scoring_config(rule,policy,real_product):
    # A process-level legacy mock judge grant is not a product/project grant.
    cfg=snapshot(rule,policy)
    if real_product and rule.kind=='ai_geval' and not policy.get('revision'):
        cfg.update(authorized=False,model=None,port=None)
    return cfg


def rescore(db,pid,rid,mid):
    lock(db); run=one(db,m.Run,pid,rid)
    if run.snapshot.get('kind')!='instant' or run.lifecycle!='completed' or run.execution!='succeeded': conflict('Expected completed instant turn')
    mv=one(db,m.MetricVersion,pid,mid); rule=Rule.model_validate(mv.rule)
    cases=rows(db,m.CaseResult,pid,run_id=rid)
    turns=rows(db,m.TurnResult,pid,case_result_id=cases[0].id) if cases else []
    if len(turns)!=1 or turns[0].execution!='succeeded' or turns[0].output is None: conflict('No confirmed reply to score')
    cr,t=cases[0],turns[0]
    old=rows(db,m.MetricResult,pid,turn_result_id=t.id)
    config=scoring_config(rule,settings(db,pid),run.snapshot['target']['adapter'] in PRODUCT_KEYS)
    existing_entry=next((e for e in old if e.metric_version_id==mid),None)
    if existing_entry is not None:
        # Only an explicit request may retry a confirmed non-dispatch.
        if not (config.get('authorized') and existing_entry.status=='unscored' and
                existing_entry.error_code in {'judge_unavailable','sdk_unavailable','judge_busy'}):
            return existing_entry
    traces=rows(db,m.TraceRow,pid,turn_result_id=t.id)
    trace=SimpleNamespace(spans=rows(db,m.SpanRow,pid,trace_id=traces[0].id)) if traces else None
    response=SimpleNamespace(status=t.execution,turn_id=t.turn_id,output=t.output,extensions=t.extensions)
    question=run.snapshot['request']['input']
    entry=existing_entry or reserve(db,pid,t.id,mid,config)
    if existing_entry is not None:
        entry.status='judging'; entry.reason='等待评分结果'; entry.error_code=None; entry.judge_config=config
    refresh_quality(db,pid,cr,run)
    db.commit()
    decision=evaluate(rule,question,response,trace,config,t.material_snapshot)
    lock(db)
    for key,val in decision.items(): setattr(entry,key,val)
    refresh_quality(db,pid,cr,run)
    db.commit(); return entry


def reserve(db,pid,tid,mid,config):
    return add(db,m.MetricResult,pid,turn_result_id=tid,metric_version_id=mid,
               status='judging',reason='等待评分结果',provider=config['provider'],judge_config=config)


def refresh_quality(db,pid,cr,run=None):
    pairs=db.execute(select(m.MetricResult.status,m.MetricVersion.rule).join(m.MetricVersion,
        m.MetricVersion.id==m.MetricResult.metric_version_id).join(m.TurnResult,
        m.TurnResult.id==m.MetricResult.turn_result_id).where(m.TurnResult.case_result_id==cr.id,
        m.MetricResult.project_id==pid)).all()
    cr.assessment=aggregate([(state,rule.get('critical',False)) for state,rule in pairs]) if cr.execution=='succeeded' else 'not_applicable'
    if run is not None: run.assessment=cr.assessment  # instant tasks contain exactly one case


def repeat(db,pid,rid,body):
    lock(db); sig=digest(dict(source=rid,selection=body.selection))
    ensure_active(db,pid)
    found=existing(db,pid,body.client_key,sig)
    if found: return found
    r=one(db,m.Run,pid,rid)
    if r.lifecycle not in TERMINAL or not r.snapshot.get('dataset_version_id'): conflict('Expected finished dataset task')
    results=rows(db,m.CaseResult,pid,run_id=rid); eligible=set()
    for cr in results:
        if r.snapshot['target']['adapter'] in PRODUCT_KEYS and cr.execution in ('running','unknown'):
            continue  # An unknown side effect is never a repeatable failed lamp operation.
        if body.selection=='safe_errors':
            if cr.execution not in ('failed','rejected'): continue
            turns=rows(db,m.TurnResult,pid,case_result_id=cr.id)
            if not turns or not all(t.error and (t.error.get('phase')=='preflight' or t.error.get('code')=='not_dispatched') for t in turns): continue
            if r.snapshot['target']['adapter'] in PRODUCT_KEYS:
                # Do not treat an upstream error's phase as proof that no earlier action ran.
                if any((t.extensions or {}).get('xiyue',{}).get('effects') not in (None,'not_dispatched') for t in turns): continue
        eligible.add(cr.case_id)
    original=r.snapshot.get('cases') or [r.snapshot['case']]
    selected=[case['id'] for case in original if case['id'] in eligible]
    if not selected: conflict('No safely repeatable cases')
    req=r.snapshot['request']; task=Task(client_key=body.client_key,target_id=r.target_id,dataset_version_id=r.snapshot['dataset_version_id'],
        case_ids=selected,metric_version_ids=req['metric_version_ids'],prompt_version_id=req.get('prompt_version_id'),config={k:v for k,v in req['config'].items() if k!='system_prompt' or not req.get('prompt_version_id')},timeout_ms=req['timeout_ms'],require_trace=req['require_trace'])
    return enqueue(db,pid,task,parent=rid,signature=sig)

