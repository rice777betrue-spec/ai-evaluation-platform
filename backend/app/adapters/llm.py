from app.adapters.contract import AdapterCapabilities, Mode, Source
from .common import StatefulMock


class MockLLMAdapter(StatefulMock):
    def get_capabilities(self):
        return AdapterCapabilities(
            Mode.MODEL,
            Source.MOCK,
            sessions=True,
            isolated_sessions=True,
            reset=True,
            system_prompt=True,
            inference_parameters=frozenset({"temperature", "max_tokens"}),
        )

    def _perform(self, q, state):
        hist = state.setdefault("inputs", [])
        before = hist[-1] if hist else "(none)"
        params = q.config.get("inference", {})
        temp = params.get("temperature", 0)
        limit = params.get("max_tokens", 128)
        label = q.config.get("system_prompt", "default")
        # Deterministic stand-in, not tokenization or stochastic sampling.
        answer = f"{label} | previous={before} | {q.input if temp == 0 else q.input.upper()}"[
            :limit
        ]
        hist.append(q.input)
        return self._result(
            q,
            answer,
            ext={
                "mock.llm": {
                    "history_count": len(hist),
                    "char_limit": limit,
                    "temperature": temp,
                }
            },
        )
