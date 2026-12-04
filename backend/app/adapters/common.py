"""In-process mock resources; no network, files, subprocesses or model calls."""

import time
from dataclasses import replace
from collections import OrderedDict
from uuid import uuid4
from app.adapters.contract import (
    Adapter,
    AdapterError,
    EvaluationResponse,
    InvalidSession,
    Source,
    Status,
    Trace,
    VERSION,
    CapabilityError,
)
from app.adapters.validation import preflight


class StatefulMock(Adapter):
    def __init__(self):
        self._sessions = {}
        self._traces = OrderedDict()
        self.active_handles = 0
        self.dispatch_count = 0

    def close(self):
        self._sessions.clear()
        self._traces.clear()

    def health_check(self):
        return True

    def create_session(self):
        sid = uuid4().hex
        self._sessions[sid] = {}
        return sid

    def _state(self, sid):
        if sid not in self._sessions:
            raise InvalidSession("session absent")
        return self._sessions[sid]

    def reset_session(self, session_id):
        self._state(session_id).clear()

    def close_session(self, session_id):
        self._state(session_id)
        del self._sessions[session_id]

    def get_trace(self, trace_id):
        if not self.get_capabilities().trace:
            raise CapabilityError("trace unsupported")
        return self._traces[
            trace_id
        ]  # KeyError = unavailable/expired, not an empty trace

    def execute(self, request, *, deadline):
        started = time.monotonic()
        preflight(request, self.get_capabilities())
        st = self._state(request.session_id) if request.session_id is not None else {}
        self.active_handles += 1
        try:
            if time.monotonic() >= deadline:
                raise TimeoutError()
            self.dispatch_count += 1
            result = self._perform(request, st)
            return replace(result, duration_ms=(time.monotonic() - started) * 1000)
        finally:
            self.active_handles -= 1

    def _result(self, q, output, *, ext=None, spans=None, error=None):
        tid = None
        if spans is not None:
            tid = uuid4().hex
            self._traces[tid] = Trace(
                tid,
                q.run_id,
                q.case_id,
                q.turn_id,
                Source.MOCK,
                tuple(spans),
                q.session_id,
            )
            if len(self._traces) > 64:
                self._traces.popitem(last=False)
        return EvaluationResponse(
            VERSION,
            q.turn_id,
            Status.FAILED if error else Status.OK,
            output,
            None,
            Source.MOCK,
            tid,
            ext or {},
            AdapterError("tool_failure", error, "execute") if error else None,
        )
