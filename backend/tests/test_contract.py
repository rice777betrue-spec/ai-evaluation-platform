import time
import unittest
from dataclasses import replace
from unittest.mock import patch

from app.adapters.contract import (
    Adapter,
    AdapterCapabilities,
    CapabilityError,
    EvaluationRequest,
    EvaluationResponse,
    Mode,
    NotDispatched,
    Source,
    Span,
    Status,
    VERSION,
)
from app.adapters.runner import AdapterRunner
from app.adapters.llm import MockLLMAdapter
from app.adapters.business import MockBusinessAdapter
from app.adapters.agent import MockAgentAdapter


def req(text="hello", **kw):
    return EvaluationRequest("run-A", "case-B", input=text, **{"turn_id": 1, **kw})


class Echo(Adapter):  # fourth adapter; deliberately implements NO optional methods
    def get_capabilities(self):
        return AdapterCapabilities(Mode.MODEL, Source.MOCK, may_have_side_effects=False)

    def health_check(self):
        return True

    def execute(self, q, *, deadline):
        return EvaluationResponse(
            VERSION, q.turn_id, Status.OK, q.input, 0, Source.MOCK
        )


class SharedHistory(
    MockLLMAdapter
):  # handles identify sessions, history is actually shared
    def __init__(self):
        super().__init__()
        self.shared = {}

    def get_capabilities(self):
        return replace(super().get_capabilities(), isolated_sessions=False, reset=False)

    def _state(self, sid):
        super()._state(sid)
        return self.shared

    def reset_session(self, sid):
        raise CapabilityError("reset unsupported")


class Acceptance(unittest.TestCase):
    def test_01_common_runner_and_single_turn(self):
        for adapter, expected in [
            (MockLLMAdapter(), "default | previous=(none) | hello"),
            (MockBusinessAdapter(), "fixed: hello"),
            (MockAgentAdapter(), "task result: hello"),
        ]:
            with self.subTest(adapter=type(adapter).__name__):
                r = AdapterRunner(adapter).run(req())
                self.assertEqual((r.status, r.output), (Status.OK, expected))
                self.assertGreaterEqual(r.duration_ms, 0)
                self.assertEqual(r.source, Source.MOCK)

    def test_02_prompt_parameters_and_multi_turn(self):
        r = AdapterRunner(MockLLMAdapter())
        with r.session(isolated=True) as sid:
            r.run(req("one", session_id=sid))
            out = r.run(
                req(
                    "two",
                    session_id=sid,
                    turn_id=2,
                    config={
                        "system_prompt": "SYS",
                        "inference": {"temperature": 1, "max_tokens": 100},
                    },
                )
            )
            self.assertEqual(out.output, "SYS | previous=one | TWO")
            self.assertEqual(out.turn_id, 2)
            self.assertEqual(
                r.run(req(config={"inference": {"max_tokens": 2}})).output, "de"
            )

    def test_03_two_sessions_memory_context_and_reset(self):
        r = AdapterRunner(MockBusinessAdapter())
        with r.session(isolated=True) as a, r.session(isolated=True) as b:

            def turn(s, i, t):
                return r.run(
                    req(t, session_id=s, turn_id=i, require_isolation=True)
                ).output

            self.assertEqual(turn(a, 1, "remember amber"), "stored")
            self.assertEqual(turn(b, 1, "recall"), "(empty)")
            self.assertEqual(turn(b, 2, "remember cobalt"), "stored")
            self.assertEqual(turn(a, 2, "previous"), "remember amber")
            self.assertEqual(turn(a, 3, "recall"), "amber")
            r.reset(a)
            self.assertEqual(turn(a, 1, "previous"), "(none)")
            self.assertEqual(turn(a, 2, "recall"), "(empty)")
            self.assertEqual(turn(b, 3, "recall"), "cobalt")
        self.assertEqual(r.run(req(session_id=a)).error.code, "invalid_session")

    def test_04_no_trace_and_no_sessions_preflight(self):
        a = MockLLMAdapter()
        r = AdapterRunner(a)
        x = r.run(req(require_trace=True))
        self.assertEqual(x.status, Status.REJECTED)
        self.assertEqual(a.dispatch_count, 0)
        with self.assertRaises(CapabilityError):
            r.trace("whatever")
        e = Echo()
        r = AdapterRunner(e)
        with patch.object(e, "execute", side_effect=AssertionError()) as execute:
            self.assertEqual(r.run(req(session_id="an-id")).error.code, "unsupported")
            execute.assert_not_called()
        for action in [
            e.create_session,
            lambda: e.close_session("x"),
            lambda: e.reset_session("x"),
            lambda: e.get_trace("x"),
        ]:
            with self.assertRaises(CapabilityError):
                action()

    def test_05_session_id_is_not_isolation(self):
        a = SharedHistory()
        r = AdapterRunner(a)
        with r.session() as s, r.session() as t:
            self.assertNotEqual(s, t)
            r.run(req("shared", session_id=s))
            self.assertIn("previous=shared", r.run(req(session_id=t)).output)
            n = a.dispatch_count
            self.assertEqual(
                r.run(req(session_id=t, require_isolation=True)).status, Status.REJECTED
            )
            self.assertEqual(n, a.dispatch_count)
            with self.assertRaises(CapabilityError):
                r.reset(s)
        with self.assertRaises(CapabilityError):
            with r.session(isolated=True):
                self.fail("must not enter")

    def test_06_trace_tree_and_missing_vs_skipped(self):
        r = AdapterRunner(MockAgentAdapter())
        result = r.run(req(require_trace=True))
        t = r.trace(result.trace_id)
        self.assertEqual(
            (t.run_id, t.case_id, t.turn_id, t.source),
            ("run-A", "case-B", 1, Source.MOCK),
        )
        d = {s.span_id: s for s in t.spans}
        self.assertEqual(d["tool"].parent_id, "plan")
        self.assertEqual(d["plan"].parent_id, "task")
        self.assertEqual(
            (d["internal"].state, d["internal"].evidence, d["internal"].detail),
            ("unknown", "missing", {}),
        )
        bad = r.run(req("fail-tool"))
        self.assertEqual((bad.status, bad.error.code), (Status.FAILED, "tool_failure"))
        t = r.trace(bad.trace_id)
        self.assertEqual(
            (t.spans[-1].state, t.spans[-1].evidence), ("skipped", "observed")
        )
        with self.assertRaises(KeyError):
            r.trace("missing-trace")

    def test_07_connection_failures_classified_by_dispatch(self):
        e = Echo()
        r = AdapterRunner(e)
        with (
            patch.object(e, "health_check", side_effect=ConnectionRefusedError()),
            patch.object(e, "execute") as ex,
        ):
            v = r.run(req())
            self.assertEqual((v.status, v.error.phase), (Status.FAILED, "preflight"))
            ex.assert_not_called()
        with patch.object(e, "execute", side_effect=NotDispatched()) as ex:
            self.assertEqual(r.run(req()).error.code, "not_dispatched")
            ex.assert_called_once()
        a = MockAgentAdapter()
        v = AdapterRunner(a).run(req("disconnect"))
        self.assertEqual(v.status, Status.UNKNOWN)
        self.assertEqual(a.dispatch_count, 1)

    def test_08_unknown_timeout_committed_once_handles_released(self):
        a = MockAgentAdapter()
        r = AdapterRunner(a)
        with r.session() as sid:
            v = r.run(req("lose-receipt", session_id=sid))
            self.assertEqual(
                (v.status, v.error.code, v.trace_id, v.output),
                (Status.UNKNOWN, "timeout", None, None),
            )
            self.assertEqual((a.dispatch_count, a.active_handles), (1, 0))
            next_result = r.run(req("next", session_id=sid, turn_id=2))
            self.assertEqual(next_result.extensions["mock.agent"]["call_number"], 2)
        self.assertFalse(a._sessions)

    def test_09_deadline_overrun_and_preflight_expiry(self):
        e = Echo()
        r = AdapterRunner(e)
        observed = []

        def late(q, *, deadline):
            observed.append(deadline)
            time.sleep(0.025)
            return EvaluationResponse(VERSION, 1, Status.OK, "late", 0, Source.MOCK)

        with patch.object(e, "execute", side_effect=late) as ex:
            v = r.run(req(timeout_ms=10))
            self.assertEqual((v.status, v.error.code), (Status.UNKNOWN, "timeout"))
            ex.assert_called_once()
            self.assertEqual(len(observed), 1)
        with (
            patch.object(
                e, "health_check", side_effect=lambda: time.sleep(0.025) or True
            ),
            patch.object(e, "execute") as ex,
        ):
            v = r.run(req(timeout_ms=10))
            self.assertEqual((v.status, v.error.code), (Status.FAILED, "timeout"))
            ex.assert_not_called()

    def test_10_immutable_business_config(self):
        a = MockBusinessAdapter()
        r = AdapterRunner(a)
        for conf in [
            {"system_prompt": "new"},
            {"inference": {"temperature": 1}},
            {"custom": {"prompt": "new"}},
        ]:
            self.assertEqual(r.run(req(config=conf)).status, Status.REJECTED)
            with self.assertRaises(CapabilityError):
                a.execute(req(config=conf), deadline=time.monotonic() + 1)
        self.assertEqual(a.dispatch_count, 0)
        v = r.run(req(extensions={"vendor.metadata": {"system_prompt": "ignored"}}))
        self.assertEqual(v.output, "fixed: hello")

    def test_11_fourth_adapter_no_core_change(self):
        r = AdapterRunner(Echo())
        self.assertEqual(r.run(req("echo")).output, "echo")
        self.assertEqual(r.run(req()).source, Source.MOCK)

    def test_12_unexpected_exception_closes_owned_resources(self):
        a = MockAgentAdapter()
        r = AdapterRunner(a)
        with self.assertRaisesRegex(RuntimeError, "caller"):
            with r.session() as sid:
                with patch.object(a, "_perform", side_effect=RuntimeError("synthetic")):
                    self.assertEqual(r.run(req(session_id=sid)).status, Status.UNKNOWN)
                self.assertEqual(a.active_handles, 0)
                self.assertIn(sid, a._sessions)
                raise RuntimeError("caller failed")
        self.assertNotIn(sid, a._sessions)

    def test_13_provenance_mismatch_not_promoted_to_real(self):
        e = Echo()
        r = AdapterRunner(e)
        with patch.object(
            e,
            "execute",
            return_value=EvaluationResponse(
                VERSION, 1, Status.OK, "not trusted", 0, Source.REAL
            ),
        ):
            v = r.run(req())
            self.assertEqual(
                (v.status, v.source, v.output, v.error.code),
                (Status.UNKNOWN, Source.MOCK, None, "invalid_response"),
            )
        with patch.object(e, "get_capabilities", side_effect=OSError()):
            self.assertEqual(r.run(req()).source, Source.UNVERIFIED)

    def test_14_invalid_version_bounds_and_types_preflight(self):
        a = MockLLMAdapter()
        r = AdapterRunner(a)
        for q in [
            req(spec_version="0.2"),
            req(turn_id=0),
            req(timeout_ms=False),
            req(config={"inference": {"max_tokens": 0.5}}),
            req(config={"inference": {"temperature": float("nan")}}),
            req(config={"inference": {"unknown": 1}}),
        ]:
            self.assertEqual(r.run(q).status, Status.REJECTED)
        self.assertEqual(a.dispatch_count, 0)

    def test_15_no_session_is_ephemeral_in_mocks(self):
        r = AdapterRunner(MockBusinessAdapter())
        r.run(req("remember temporary"))
        self.assertEqual(r.run(req("recall")).output, "(empty)")

    def test_16_invalid_trace_not_repaired(self):
        a = MockAgentAdapter()
        r = AdapterRunner(a)
        t = r.trace(r.run(req()).trace_id)
        for broken in [
            Span("orphan", "missing-parent", "step", "completed", "observed"),
            Span("x", None, "undocumented", "skipped", "missing"),
        ]:
            with patch.object(a, "get_trace", return_value=replace(t, spans=(broken,))):
                with self.assertRaises(ValueError):
                    r.trace(t.trace_id)


if __name__ == "__main__":
    unittest.main()
