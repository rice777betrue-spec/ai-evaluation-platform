from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import patch
import pytest
from app.adapters.contract import EvaluationRequest
from app.adapters.registry import Registry, MockAgentAdapter
from app.adapters.runner import AdapterRunner
from app.evaluation.rules import aggregate, score
from app.schemas import Rule


@pytest.fixture
def sample():
    q = EvaluationRequest("r", "c", 1, "abc")
    a = MockAgentAdapter()
    runner = AdapterRunner(a)
    r = runner.run(q)
    t = runner.trace(r.trace_id, request=q)
    return q, a, runner, r, t


@pytest.mark.parametrize(
    "kind,value,expected",
    [
        ("exact", "task result: abc", "passed"),
        ("contains", "abc", "passed"),
        ("not_contains", "abc", "failed"),
        ("regex", "a[b]c$", "passed"),
        ("field_exists", "/extensions/mock.agent/call_number", "passed"),
        ("field_exists", "/absent", "failed"),
    ],
)
def test_rules(sample, kind, value, expected):
    _, _, _, r, t = sample
    assert score(Rule(kind=kind, value=value), r, t)[0] == expected


def test_scoring_errors_and_veto(sample):
    _, _, _, r, t = sample
    with patch("app.evaluation.rules.regex.search", side_effect=TimeoutError):
        assert score(Rule(kind="regex", value=".*"), r, t)[0] == "scoring_error"
    assert (
        aggregate(
            [
                ("failed", True),
                ("insufficient_evidence", False),
                ("scoring_error", False),
            ]
        )
        == "failed"
    )
    assert aggregate([("failed", False), ("scoring_error", False)]) == "scoring_error"
    assert (
        aggregate([("passed", False), ("insufficient_evidence", False)])
        == "insufficient_evidence"
    )
    assert (
        score(Rule(kind="behavior", value="never seen", state="skipped"), r, t)[0]
        == "insufficient_evidence"
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"run_id": "wrong"},
        {"case_id": "wrong"},
        {"turn_id": 2},
        {"session_id": "wrong"},
    ],
)
def test_trace_binding(sample, changes):
    q, a, runner, r, t = sample
    with (
        patch.object(a, "get_trace", return_value=replace(t, **changes)),
        pytest.raises(ValueError),
    ):
        runner.trace(r.trace_id, request=q)


def test_unknown_span_timing(sample):
    q, a, runner, r, t = sample
    s = t.spans[0]
    stamp = datetime.now(timezone.utc)
    for change in (
        {"duration_ms": -1},
        {"duration_ms": float("nan")},
        {"started_at": datetime.now()},
        {"span_type": ""},
    ):
        with (
            patch.object(
                a, "get_trace", return_value=replace(t, spans=(replace(s, **change),))
            ),
            pytest.raises(ValueError),
        ):
            runner.trace(r.trace_id, request=q)
    with patch.object(
        a,
        "get_trace",
        return_value=replace(
            t, spans=(replace(s, started_at=stamp, duration_ms=1.25),)
        ),
    ):
        assert runner.trace(r.trace_id, request=q).spans[0].duration_ms == 1.25


def test_resources_release_on_error():
    reg = Registry()
    reg.register("test", MockAgentAdapter)
    with pytest.raises(ArithmeticError):
        with reg.lease("test") as a:
            runner = AdapterRunner(a)
            with runner.session(isolated=True) as sid:
                runner.run(EvaluationRequest("r", "c", 1, "abc", sid))
                raise ArithmeticError()
    assert not a._sessions and not a._traces and a.active_handles == 0


def test_foreign_trace_not_persisted(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session
    from app import models as m
    from app.adapters.registry import registry
    from app.repositories.scoped import add
    from app.services.runs import execute
    from app.schemas import Submit

    class WrongTrace(MockAgentAdapter):
        def get_trace(self, trace_id):
            return replace(super().get_trace(trace_id), run_id="elsewhere")

    monkeypatch.setitem(registry.factories, "test.foreign", WrongTrace)
    engine = create_engine("sqlite://")
    try:
        m.Base.metadata.create_all(engine)
        with Session(engine) as db:
            p = m.Project(name="synthetic", token_hash="not-a-real-credential")
            db.add(p)
            db.flush()
            target = add(db, m.Target, p.id, name="fixture", adapter="test.foreign")
            ds = add(db, m.Dataset, p.id, name="fixture")
            v = add(db, m.DatasetVersion, p.id, dataset_id=ds.id, number=1)
            case = add(
                db, m.TestCase, p.id, version_id=v.id, name="fixture", turns=["abc"]
            )
            metric = add(db, m.Metric, p.id, name="lookup")
            mv = add(
                db,
                m.MetricVersion,
                p.id,
                metric_id=metric.id,
                number=1,
                rule={
                    "kind": "behavior",
                    "value": "synthetic_lookup",
                    "state": "completed",
                },
            )
            run = execute(
                db,
                p.id,
                Submit(
                    target_id=target.id, case_id=case.id, metric_version_ids=[mv.id]
                ),
            )
            assert (run.execution, run.assessment) == (
                "succeeded",
                "insufficient_evidence",
            )
            turn = db.scalars(select(m.TurnResult)).one()
            assert (turn.output, turn.evidence) == ("task result: abc", "invalid")
            assert (
                db.scalar(select(m.TraceRow)) is None
                and db.scalar(select(m.SpanRow)) is None
            )
    finally:
        engine.dispose()
