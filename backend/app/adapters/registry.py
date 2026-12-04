from contextlib import contextmanager
from .agent import MockAgentAdapter
from .business import MockBusinessAdapter
from .llm import MockLLMAdapter


class Registry:
    def __init__(self):
        self.factories = {}

    def register(self, key, factory):
        if key in self.factories:
            raise ValueError("duplicate adapter key")
        self.factories[key] = factory

    @contextmanager
    def lease(self, key):
        instance = self.factories[key]()
        try:
            yield instance
        finally:
            instance.close()


registry = Registry()
for key, factory in [
    ("mock.llm", MockLLMAdapter),
    ("mock.business", MockBusinessAdapter),
    ("mock.agent", MockAgentAdapter),
]:
    registry.register(key, factory)
