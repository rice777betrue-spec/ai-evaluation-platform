"""Single database owner / single dispatcher. Adapters never receive a DB session."""
from contextlib import ExitStack
from threading import Event, Thread
from types import SimpleNamespace
from time import monotonic
import logging
from sqlalchemy import select, update
from app import models as m
from app.adapters.contract import AdapterError, EvaluationRequest, EvaluationResponse, Status, VERSION, CapabilityError
from app.adapters.registry import registry
from app.adapters.runner import AdapterRunner
from app.core.db import Session
from app.evaluation.rules import aggregate
from app.services.runs import collect_evidence, persist_turn
from app.services.tasks import lock, refresh_quality, reserve
from app.schemas import Rule
from app.evaluation.materials import freeze
from app.evaluation.providers import evaluate, snapshot


def finish(run, results):
    run.lifecycle='completed'
    run.execution=next((x for x in ('unknown','failed','rejected') if any(r.execution==x for r in results)), 'succeeded')
    run.assessment=aggregate([(r.assessment,False) for r in results]) if run.execution=='succeeded' else 'not_applicable'


def apply_boundary_control(run):
    if run.lifecycle not in ('pausing', 'stopping'):
        return False
    paused = run.lifecycle == 'pausing'
    run.lifecycle = 'paused' if paused else 'stopped'
    run.execution = 'pending' if paused else 'stopped'
    return True


def reconcile(db):
    for entry in db.scalars(select(m.MetricResult).filter_by(status='judging')):
        entry.status='judge_unknown'; entry.error_code='judge_interrupted'; entry.reason='评分中断，结果未知，不自动重发。'
        cr=db.get(m.CaseResult, db.get(m.TurnResult,entry.turn_result_id).case_result_id)
        run=db.get(m.Run,cr.run_id)
        refresh_quality(db,cr.project_id,cr,run if run.lifecycle=='completed' else None)
    for run in db.scalars(select(m.Run).where((m.Run.lifecycle.in_(['running','pausing','stopping'])) | (m.Run.execution=='running'))):
        results=list(db.scalars(select(m.CaseResult).filter_by(run_id=run.id)))
        inflight=[r for r in results if r.execution=='running']
        if not inflight:
            if apply_boundary_control(run):
                continue
            if results and all(r.execution != 'pending' for r in results):
                finish(run,results)
                continue
        for r in inflight:
            r.execution='unknown'; r.assessment='not_applicable'
        run.lifecycle='interrupted'; run.execution='unknown' if inflight else 'interrupted'; run.assessment='not_applicable'
    db.commit()


class Worker:
    def __init__(self):
        self.stop = Event()
        self.thread = Thread(target=self.loop, name='serial-evaluation')
        self.sessions = {}

    def expire(self, all_sessions=False):
        for key,(stack,_,_,used) in list(self.sessions.items()):
            if all_sessions or monotonic()-used>900:
                stack.close(); del self.sessions[key]

    def loop(self):
        try:
            while not self.stop.is_set():
                self.expire()
                with Session() as db:
                    rid=db.scalar(select(m.Run.id).where(m.Run.lifecycle.in_(['queued','running','pausing','stopping'])).order_by(m.Run.created_at,m.Run.id).limit(1))
                if not rid:
                    self.stop.wait(.075); continue
                try:
                    self.step(rid)
                except Exception:
                    logging.getLogger(__name__).exception('Worker fault for run %s',rid)
                    with Session.begin() as db:
                        db.execute(update(m.CaseResult).where(m.CaseResult.run_id==rid,m.CaseResult.execution=='running').values(execution='unknown',assessment='not_applicable'))
                        db.execute(update(m.Run).where(m.Run.id==rid).values(lifecycle='failed',execution='unknown',assessment='not_applicable'))
        finally:
            self.expire(True)

    def step(self,rid):
        with Session.begin() as db:
            lock(db); run=db.get(m.Run,rid); snap=run.snapshot; pid=run.project_id
            results=list(db.scalars(select(m.CaseResult).filter_by(run_id=rid)))
            if apply_boundary_control(run): return
            if run.lifecycle not in ('queued','running'): return
            pending={r.case_id or r.id:r for r in results if r.execution=='pending'}
            if not pending:
                finish(run,results); return
            case=next(c for c in snap['cases'] if c['id'] in pending); result=pending[case['id']]; result.execution=run.execution='running'; run.lifecycle='running'; crid=result.id
        # The dispatch marker is durable before any external work.
        req=snap['request']; instant=snap['kind']=='instant'; key=(pid,snap['target']['id'],snap['conversation'])
        metrics=[(v['version_id'],Rule.model_validate(v['rule']),v.get('judge_config')) for v in snap['metrics']]
        with ExitStack() as scratch:
            can_keep=instant and snap['target']['capabilities']['isolated_sessions']; unavailable=False
            if can_keep and key in self.sessions:
                stack,runner,sid,_=self.sessions[key]; self.sessions[key]=(stack,runner,sid,monotonic())
            else:
                runner=AdapterRunner(scratch.enter_context(registry.lease(snap['target']['adapter'])))
                unavailable=bool(snap['previous']); sid=None
                isolated=can_keep or (not instant and snap.get('require_case_isolation',True))
                if isolated and not unavailable:
                    try: sid=scratch.enter_context(runner.session(isolated=True))
                    except CapabilityError: unavailable=True
                if can_keep and not unavailable:
                    if len(self.sessions)>=64:
                        oldest=min(self.sessions,key=lambda k:self.sessions[k][3]); self.sessions.pop(oldest)[0].close()
                    self.sessions[key]=(scratch.pop_all(),runner,sid,monotonic())
            for i,inp in enumerate(case['turns'],len(snap['history']) if instant else 1):
                q=EvaluationRequest(rid,case['id'],i,inp,sid,req['config'],req['timeout_ms'],require_isolation=bool(sid),require_trace=req['require_trace'],extensions={'platform.span_timing':'require_case_isolation' not in snap and snap.get('implementation_version') in ('DEV-003B','DEV-003D')})
                if unavailable:
                    r=EvaluationResponse(VERSION,i,Status.REJECTED,None,None,snap['target']['capabilities']['source'],error=AdapterError('unsupported','Isolated session is unavailable or expired','preflight'))
                else: r=runner.run(q)
                collected = collect_evidence(q, r, runner)
                with Session.begin() as db:
                    tid=persist_turn(db,pid,SimpleNamespace(id=crid),q,r,collected,[],[],commit=False)
                    material=freeze(db,pid,crid,snap,case,i,q,r,collected[0]); db.get(m.TurnResult,tid).material_snapshot=material
                    pending_scores=[]
                    for mid,rule,config in metrics:
                        cfg=config or snapshot(rule)
                        entry=reserve(db,pid,tid,mid,cfg); pending_scores.append((entry.id,rule,cfg))
                    if r.status!=Status.OK or instant or i==len(case['turns']):
                        cr=db.get(m.CaseResult,crid); cr.execution=r.status; refresh_quality(db,pid,cr)
                for eid,rule,cfg in pending_scores:
                    decision=evaluate(rule,inp,r,collected[0],cfg,material)
                    with Session.begin() as db:
                        entry=db.get(m.MetricResult,eid)
                        for field,value in decision.items(): setattr(entry,field,value)
                        refresh_quality(db,pid,db.get(m.CaseResult,crid))
                if r.status!=Status.OK:
                    if key in self.sessions: self.sessions.pop(key)[0].close()
                    break
