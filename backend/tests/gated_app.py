"""Only imported by the disposable acceptance-test subprocess."""
import os
import time
from pathlib import Path
from app.main import app
from app.adapters.registry import registry
from app.adapters.llm import MockLLMAdapter
from app.adapters.contract import NotDispatched


class GatedLLM(MockLLMAdapter):
    def execute(self, request, *, deadline):
        if request.input == 'not-accepted':
            raise NotDispatched()
        return super().execute(request, deadline=deadline)

    def _perform(self, q, state):
        root = Path(os.environ['GATE_DIR'])
        with (root / 'dispatched').open('a', encoding='utf8') as f:
            print(q.input, file=f)
        if q.input.startswith('gate'):
            until = time.monotonic() + 18
            while not (root / q.input).exists():
                if time.monotonic() > until:
                    raise TimeoutError()
                time.sleep(.025)
        return super()._perform(q, state)


registry.factories['mock.llm'] = GatedLLM
