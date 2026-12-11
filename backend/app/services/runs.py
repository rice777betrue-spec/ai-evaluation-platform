from contextlib import nullcontext
from dataclasses import asdict
from sqlalchemy import update
from app import models as m
from app.adapters.contract import (
    CapabilityError,
    EvaluationRequest,
    EvaluationResponse,
    AdapterError,
    Status,
    VERSION,
)
from app.adapters.validation import check_caps
from app.adapters.registry import registry, PRODUCT_KEYS
from app.adapters.runner import AdapterRunner
from app.evaluation.providers import evaluate, snapshot as judge_snapshot
from app.evaluation.rules import aggregate
from app.repositories.scoped import add, one, rows
from app.schemas import Rule


def capabilities(adapter):
    c = asdict(check_caps(adapter.get_capabilities()))
    c.update(
        versions=list(c["versions"]),
        inference_parameters=sorted(c["inference_parameters"]),
    )
    return c


def recover(db):
    # Supported topology: a single server owns this SQLite file.
    for model in (m.Run, m.CaseResult):
        db.execute(
            update(model)
            .where(model.execution == "running")
            .values(execution="unknown", assessment="not_applicable")
        )
    db.commit()


def collect_evidence(q, r, runner):
    trace = None
    evidence = "unavailable"
    if r.trace_id:
        try:
            trace = runner.trace(r.trace_id, request=q)
            evidence = "observed" if trace.spans else "empty"
        except (ValueError, TypeError):
            evidence = "invalid"
        except Exception:
            evidence = "unavailable"
    return trace, evidence


def persist_turn(db, pid, case_result, q, r, collected, metric_versions, scores, *, commit=True):
    trace, evidence = collected
    turn = add(
        db,
        m.TurnResult,
        pid,
        case_result_id=case_result.id,
        turn_id=q.turn_id,
        execution=r.status,
        output=r.output,
        source=r.source,
        duration_ms=r.duration_ms,
        extensions=r.extensions,
        error=asdict(r.error) if r.error else None,
        evidence=evidence,
    )
    if trace:
        row = add(
            db,
            m.TraceRow,
            pid,
            turn_result_id=turn.id,
            adapter_trace_id=trace.trace_id,
            run_id=q.run_id,
            case_id=q.case_id,
            turn_id=q.turn_id,
            source=trace.source,
        )
        for span in trace.spans:
            data = asdict(span)
            data["started_at"] = (
                span.started_at.isoformat() if span.started_at else None
            )
            add(db, m.SpanRow, pid, trace_id=row.id, **data)
    for version in metric_versions:
        rule = Rule.model_validate(version.rule)
        if not commit:
            raise RuntimeError("Judge must run outside write transaction")
        db.commit()
        decision = evaluate(rule, q.input, r, trace, judge_snapshot(rule))
        add(
            db,
            m.MetricResult,
            pid,
            turn_result_id=turn.id,
            metric_version_id=version.id,
            **decision,
        )
        scores.append((decision["status"], rule.critical))
    if commit:
        db.commit()
    return turn.id


def execute(db, pid, body):
    target = one(db, m.Target, pid, body.target_id)
    case = one(db, m.TestCase, pid, body.case_id)
    version = one(db, m.DatasetVersion, pid, case.version_id)
    metrics = [one(db, m.MetricVersion, pid, k) for k in body.metric_version_ids]
    scores = []
    execution = Status.OK
    if target.adapter in PRODUCT_KEYS:
        # This obsolete synchronous helper lacks a durable dispatch plan. HTTP /runs
        # already submits to the normal, explicitly isolated task worker.
        raise CapabilityError('真实产品只能经隔离的任务调度器调用')
    with registry.lease_target(pid,target.id,target.adapter) as adapter:
        caps = capabilities(adapter)
        runner = AdapterRunner(adapter)
        snapshot = {
            "api_version": "v1",
            "adapter_spec_version": VERSION,
            "implementation_version": "DEV-001.1",
            "target": {
                "id": target.id,
                "name": target.name,
                "adapter": target.adapter,
                "capabilities": caps,
            },
            "dataset_id": version.dataset_id,
            "dataset_version_id": version.id,
            "dataset_version": version.number,
            "case": {"id": case.id, "name": case.name, "turns": case.turns},
            "request": body.model_dump(),
            "metrics": [
                {
                    "metric_id": v.metric_id,
                    "version_id": v.id,
                    "number": v.number,
                    "rule": v.rule,
                }
                for v in metrics
            ],
        }
        run = add(
            db,
            m.Run,
            pid,
            target_id=target.id,
            snapshot=snapshot,
            source=caps["source"],
            execution="running",
            assessment="not_applicable",
        )
        result = add(
            db,
            m.CaseResult,
            pid,
            run_id=run.id,
            case_id=case.id,
            execution="running",
            assessment="not_applicable",
        )
        db.commit()
        isolated = len(case.turns) > 1 or body.require_isolation
        try:
            with (
                runner.session(isolated=True) if isolated else nullcontext(None)
            ) as sid:
                for n, text in enumerate(case.turns, 1):
                    q = EvaluationRequest(
                        run.id,
                        case.id,
                        n,
                        text,
                        sid,
                        body.config,
                        body.timeout_ms,
                        require_isolation=isolated,
                        require_trace=body.require_trace,
                    )
                    r = runner.run(q)
                    persist_turn(db, pid, result, q, r, collect_evidence(q, r, runner), metrics, scores)
                    execution = r.status
                    if execution != Status.OK:
                        break
        except CapabilityError:
            # Only session acquisition is expected to reject at this boundary.
            if scores:
                raise
            execution = Status.REJECTED
            q = EvaluationRequest(run.id, case.id, 1, case.turns[0])
            r = EvaluationResponse(
                VERSION,
                1,
                execution,
                None,
                None,
                caps["source"],
                error=AdapterError(
                    "unsupported", "isolated session unavailable", "preflight"
                ),
            )
            persist_turn(db, pid, result, q, r, collect_evidence(q, r, runner), metrics, scores)
        except Exception:
            db.rollback()
            result.execution = run.execution = "unknown"
            result.assessment = run.assessment = "not_applicable"
            db.commit()
            raise
        result.execution = run.execution = execution
        result.assessment = run.assessment = (
            aggregate(scores) if execution == Status.OK else "not_applicable"
        )
        db.commit()
        return run


def case_detail(db, pid, cr):
    def fields(row):
        return {c.name: getattr(row, c.name) for c in row.__table__.columns}

    turns = []
    for t in rows(
        db, m.TurnResult, pid, case_result_id=cr.id, order=m.TurnResult.turn_id
    ):
        traces = rows(db, m.TraceRow, pid, turn_result_id=t.id)
        turns.append(
            dict(
                **fields(t),
                trace=traces[0] if traces else None,
                scores=rows(db, m.MetricResult, pid, turn_result_id=t.id),
            )
        )
    return dict(**fields(cr), turns=turns)
