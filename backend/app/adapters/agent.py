from dataclasses import replace
from app.adapters.contract import AdapterCapabilities, Mode, Source, Span
from .common import StatefulMock


class MockAgentAdapter(StatefulMock):
    def get_capabilities(self):
        return AdapterCapabilities(
            Mode.AGENT,
            Source.MOCK,
            sessions=True,
            isolated_sessions=True,
            reset=True,
            trace=True,
        )

    def _perform(self, q, state):
        fail = q.input == "fail-tool"
        nodes = [
            Span("task", None, "task", "failed" if fail else "completed", "observed"),
            Span("plan", "task", "plan", "completed", "observed"),
            Span(
                "tool",
                "plan",
                "synthetic_lookup",
                "failed" if fail else "completed",
                "observed",
            ),
        ]
        if fail:
            nodes.append(
                Span(
                    "finish",
                    "task",
                    "compose",
                    "skipped",
                    "observed",
                    {"reason": "tool failed"},
                )
            )
            return self._result(
                q,
                None,
                spans=[replace(s, span_type=s.name) for s in nodes],
                error="synthetic tool failed",
            )
        # Declared evidence slot only. No observation of the tool's internal steps.
        nodes.append(
            Span("internal", "tool", "tool_internal_evidence", "unknown", "missing")
        )
        state["calls"] = state.get("calls", 0) + 1
        if q.input == "lose-receipt":
            raise TimeoutError("simulated after mutation")
        if q.input == "disconnect":
            raise ConnectionResetError("simulated after mutation")
        nodes.append(Span("finish", "task", "compose", "completed", "observed"))
        return self._result(
            q,
            "task result: " + q.input,
            spans=[replace(s, span_type=s.name) for s in nodes],
            ext={"mock.agent": {"call_number": state["calls"]}},
        )
