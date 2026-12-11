from contextlib import contextmanager
from .agent import MockAgentAdapter
from .business import MockBusinessAdapter
from .llm import MockLLMAdapter


from .xiyue import KEYS as PRODUCT_KEYS
from .contract import CapabilityError


class Registry:
    def __init__(self):
        self.factories = {}

    def register(self, key, factory):
        if key in self.factories:
            raise ValueError("duplicate adapter key")
        self.factories[key] = factory

    @contextmanager
    def lease(self, key):
        if key in PRODUCT_KEYS:
            raise CapabilityError("A real product requires a project-scoped target binding")
        instance = self.factories[key]()
        try:
            yield instance
        finally:
            instance.close()


    @contextmanager
    def lease_target(self, pid, tid, key):
        if key not in PRODUCT_KEYS:
            with self.lease(key) as instance:
                yield instance
            return
        from .xiyue.bindings import resolve
        from .xiyue.adapter import XiyueAdapter
        binding = resolve(pid, tid, key)
        if binding.resident:
            from .xiyue.resident import ResidentAdapter
            instance = ResidentAdapter(binding)
        else:
            instance = XiyueAdapter(binding)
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
