"""Read the run plan and evidence, never infer quality from execution state."""

from collections import Counter, defaultdict
from sqlalchemy import select, text
from app import models as m
from app.repositories.scoped import one, rows
from app.services.tasks import stats
from app.adapters.xiyue.provenance import REPORT_FIELDS


def fields(obj, keys):
    return {k: getattr(obj, k) for k in keys.split()}


def read_snapshot(db):
    # sqlite3 legacy mode does not BEGIN for SELECTs. Avoid mixing worker commits.
    if not db.connection().connection.driver_connection.in_transaction:
        db.execute(text("BEGIN"))


def report(db, pid, rid):
    read_snapshot(db)
    run = one(db, m.Run, pid, rid)
    snap = run.snapshot
    cases = rows(db, m.CaseResult, pid, run_id=rid)
    records = {}
    groups = defaultdict(list)
    plan = {c.get("id"): c for c in snap.get("cases") or [snap.get("case") or {}]}
    for c in cases:
        key = c.case_id or c.id
        records[c.id] = dict(
            **fields(c, "id case_id execution assessment"),
            plan=plan.get(key, {}),
            turns=[],
        )
    case_ids = select(m.CaseResult.id).filter_by(project_id=pid, run_id=rid)
    turn_ids = (
        select(m.TurnResult.id)
        .filter_by(project_id=pid)
        .where(m.TurnResult.case_result_id.in_(case_ids))
    )

    def scoped(model, fk, ids):
        return db.scalars(select(model).filter_by(project_id=pid).where(fk.in_(ids)))

    scores = defaultdict(list)
    failures = Counter()
    for v in scoped(m.MetricResult, m.MetricResult.turn_result_id, turn_ids):
        s = fields(
            v,
            "metric_version_id status reason score provider duration_ms error_code judge_config",
        )
        scores[v.turn_result_id].append(s)
        groups[v.metric_version_id].append(s)
    trace_ids = (
        select(m.TraceRow.id)
        .filter_by(project_id=pid)
        .where(m.TraceRow.turn_result_id.in_(turn_ids))
    )
    spans = defaultdict(list)
    traces = {}
    for s in scoped(m.SpanRow, m.SpanRow.trace_id, trace_ids):
        spans[s.trace_id].append(
            fields(
                s,
                "span_id parent_id name span_type state evidence detail started_at duration_ms",
            )
        )
    for t in scoped(m.TraceRow, m.TraceRow.turn_result_id, turn_ids):
        traces[t.turn_result_id] = dict(id=t.id, adapter_trace_id=t.adapter_trace_id, spans=spans[t.id])
    for t in db.scalars(
        select(m.TurnResult)
        .filter_by(project_id=pid)
        .where(m.TurnResult.case_result_id.in_(case_ids))
        .order_by(m.TurnResult.turn_id)
    ):
        records[t.case_result_id]["turns"].append(
            dict(
                **fields(
                    t, "id turn_id execution output source evidence duration_ms error"
                ),
                **({"extensions": {"xiyue": {k: v for k,v in t.extensions["xiyue"].items() if k in REPORT_FIELDS}}}
                   if isinstance((t.extensions or {}).get("xiyue"), dict) else {}),
                scores=scores[t.id],
                trace=traces.get(t.id),
            )
        )
    rules = {
        v.get("version_id"): v.get("rule", {}).get("kind", "unknown")
        for v in snap.get("metrics", [])
    }
    measures = {}
    for vid in rules.keys() | groups.keys():
        group = groups[vid]
        if (
            vid not in rules
        ):  # manual scoring may add a version after original submission
            mv = one(db, m.MetricVersion, pid, vid)
            rules[vid] = mv.rule.get("kind", "unknown")
        valid = [
            s["score"]
            for s in group
            if s["status"] in ("passed", "failed") and s["score"] is not None
        ]
        measures[vid] = dict(
            kind=rules.get(vid),
            version=fields(
                one(db, m.MetricVersion, pid, vid), "id number metric_id rule"
            ),
            states=dict(Counter(s["status"] for s in group)),
            mean=sum(valid) / len(valid) if valid else None,
            n=len(valid),
        )
    for c in records.values():
        if c["execution"] == "succeeded" and c["assessment"] == "failed":
            kinds = {
                rules.get(s["metric_version_id"], "unknown")
                for t in c["turns"]
                for s in t["scores"]
                if s["status"] == "failed"
            }
            failures.update(kinds or {"unknown"})
    return dict(
        kind="task",
        assessments=dict(
            Counter(c.assessment for c in cases if c.execution == "succeeded")
        ),
        run=fields(run, "id created_at source lifecycle execution assessment"),
        snapshot=snap,
        stats=stats(cases),
        execution=dict(Counter(c.execution for c in cases)),
        metrics=measures,
        failure_types=dict(failures),
        cases=list(records.values()),
    )
