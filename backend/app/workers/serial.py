"""Single database owner / single dispatcher. Adapters never receive a DB session."""
from contextlib import ExitStack, contextmanager
from threading import Event, Thread, RLock
from types import SimpleNamespace
from time import monotonic
import logging
from sqlalchemy import select, update
from app import models as m
from app.adapters.contract import AdapterError, EvaluationRequest, EvaluationResponse, Status, VERSION, CapabilityError
from app.adapters.registry import registry, PRODUCT_KEYS
from app.adapters.xiyue.bindings import BindingError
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


@contextmanager
def owned_session(runner, on_cleanup_error=None):
    resources=ExitStack()
    sid=resources.enter_context(runner.session(isolated=True))
    try:
        yield sid
    finally:
        try: resources.close()
        except BindingError:
            # Cleanup is already gated in the product ledger. Do not overwrite a
            # confirmed turn, abort another target's work or kill the worker loop.
            logging.getLogger(__name__).warning('Product session needs operator reconciliation')
            if on_cleanup_error:
                on_cleanup_error(sid)


class Worker:
    def __init__(self):
        self.stop = Event()
        self.thread = Thread(target=self.loop, name='serial-evaluation')
        self.sessions = {}
        self.session_lock = RLock()
        self.close_requests = set()
        self.resident_recovery = {}
        self.last_recovery = 0

    def recover_resident_resources(self):
        if monotonic()-self.last_recovery < 5:
            return
        self.last_recovery = monotonic()
        for key,(adapter,sid) in list(self.resident_recovery.items())[:4]:
            try:
                adapter.reclaim_resources()  # original receipts/cancel only; never execution/reload
                adapter.book.available()
                if sid:
                    adapter.end_if_active(sid)
                else:
                    for ident in adapter.orphan_creates:
                        control=adapter.book.control(ident)
                        if control['state']=='done' and control['sid']:
                            adapter.end_if_active(control['sid'])
                del self.resident_recovery[key]
            except Exception:
                # Keep durable unknown state; never remove a hold to make progress.
                pass

    def conversation_state(self, key):
        # Read-only metadata; no device probe and no replay after a process restart.
        with self.session_lock:
            value = self.sessions.get(key)
            if key in self.close_requests:
                return 'closing'
            if not value or monotonic()-value[3] > 900:
                return 'expired_or_closed'
            return 'active'

    def request_close(self, key):
        with self.session_lock:
            if key in self.close_requests:
                return False
            if key not in self.sessions:
                return True
            self.close_requests.add(key)
            return False

    def expire(self, all_sessions=False):
        for key, value in list(self.sessions.items()):
            with self.session_lock:
                due = all_sessions or key in self.close_requests or monotonic()-value[3] > 900
                if due:
                    self.sessions.pop(key, None)
            if due:
                try:
                    value[0].close()
                except Exception:
                    # A cleanup fault must not kill the dispatcher or replay a turn.
                    logging.getLogger(__name__).exception('Conversation cleanup needs reconciliation')
                finally:
                    with self.session_lock:
                        self.close_requests.discard(key)

    def loop(self):
        try:
            # Reconcile only pre-existing v2 logical sessions after process recovery.
            from app.services.resident_connections import is_resident, make_binding
            from app.adapters.xiyue.resident import ResidentAdapter
            with Session() as db:
                for c in db.scalars(select(m.ProductConnection)):
                    if not is_resident(c) or not c.enabled or not c.verified:
                        continue
                    try:
                        adapter=ResidentAdapter(make_binding(db,c))
                        for s in adapter.book.receipts()['sessions']:
                            self.resident_recovery[(c.project_id,c.target_id,s['sid'])]=(adapter,s['sid'])
                        adapter.orphan_creates=[v['id'] for v in adapter.book.receipts()['controls'] if v['op']=='create']
                        if adapter.orphan_creates:
                            self.resident_recovery[(c.project_id,c.target_id,'create')]=(adapter,None)
                    except (ValueError,CapabilityError):
                        continue
            while not self.stop.is_set():
                self.expire()
                self.recover_resident_resources()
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
            target=snap['target']; real=target['adapter'] in PRODUCT_KEYS
            can_keep=instant and target['capabilities']['isolated_sessions'] and req.get('session_mode')!='single'; unavailable=None; runner=sid=None
            try:
                if can_keep and key in self.sessions:
                    stack,runner,sid,_=self.sessions[key]
                    if real:
                        runner.adapter.current()
                        if runner.adapter.b.snapshot()!=target.get('xiyue'): raise BindingError('会话版本已改变')
                    self.sessions[key]=(stack,runner,sid,monotonic())
                else:
                    adapter=scratch.enter_context(registry.lease_target(pid,target['id'],target['adapter']))
                    runner=AdapterRunner(adapter)
                    if real and adapter.b.snapshot()!=target.get('xiyue'): raise BindingError('排队后绑定或模型版本已改变；未派发')
                    if snap['previous']: raise CapabilityError('会话已过期，请重新开始评测')
                    if real or can_keep or (not instant and snap.get('require_case_isolation',True)):
                        def deferred_cleanup(value):
                            if real and runner.adapter.b.resident:
                                self.resident_recovery[(pid,target['id'],value)]=(runner.adapter,value)
                        sid=scratch.enter_context(owned_session(runner,on_cleanup_error=deferred_cleanup))
                    if can_keep:
                        if len(self.sessions)>=64:
                            oldest=min(self.sessions,key=lambda k:self.sessions[k][3]); self.sessions.pop(oldest)[0].close()
                        self.sessions[key]=(scratch.pop_all(),runner,sid,monotonic())
            except CapabilityError as exc:
                unavailable=str(exc) or '隔离会话不可用'
            for i,inp in enumerate(case['turns'],len(snap['history']) if instant else 1):
                q=EvaluationRequest(rid,case['id'],i,inp,sid,req['config'],req['timeout_ms'],require_isolation=bool(sid),require_trace=req['require_trace'],extensions={'platform.span_timing':'require_case_isolation' not in snap and snap.get('implementation_version') in ('DEV-003B','DEV-003D')})
                if unavailable:
                    r=EvaluationResponse(VERSION,i,Status.REJECTED,None,None,snap['target']['capabilities']['source'],error=AdapterError('unsupported',unavailable,'preflight'))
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
                    if runner and real and runner.adapter.b.resident:
                        self.resident_recovery[(pid,target['id'],sid)] = (runner.adapter,sid)
                    if key in self.sessions: self.sessions.pop(key)[0].close()
                    break
                if instant and ((r.extensions or {}).get('xiyue') or {}).get('speech',{}).get('reason')=='standby':
                    if key in self.sessions: self.sessions.pop(key)[0].close()
                    break
