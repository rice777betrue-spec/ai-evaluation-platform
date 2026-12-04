"""One dispatch path for any Adapter. No retries, implicit sessions or scoring."""

import time
import math
from datetime import datetime
from contextlib import contextmanager
from dataclasses import replace
from app.adapters.contract import (
    Adapter,
    AdapterError,
    CapabilityError,
    EvaluationRequest,
    EvaluationResponse,
    InvalidSession,
    NotDispatched,
    Source,
    Span,
    Status,
    Trace,
    VERSION,
)


from app.adapters.validation import check_caps, preflight, json_object


class AdapterRunner:
    def __init__(self, adapter: Adapter):
        self.adapter = adapter

    def run(self, q: EvaluationRequest) -> EvaluationResponse:
        start = time.monotonic()
        phase = "preflight"
        source = Source.UNVERIFIED

        def fail(status, code, message):
            return EvaluationResponse(
                VERSION,
                q.turn_id,
                status,
                None,
                (time.monotonic() - start) * 1000,
                source,
                error=AdapterError(code, message, phase),
            )

        try:
            try:
                c = check_caps(self.adapter.get_capabilities())
            except ValueError:
                return fail(
                    Status.FAILED,
                    "invalid_capabilities",
                    "invalid adapter capability descriptor",
                )
            source = c.source
            preflight(q, c)
            deadline = start + q.timeout_ms / 1000
            try:
                healthy = self.adapter.health_check()
            except TimeoutError:
                raise
            except Exception:
                return fail(
                    Status.FAILED, "unavailable", "health check failed; not dispatched"
                )
            if healthy is not True:
                return fail(
                    Status.FAILED, "unavailable", "health check failed; not dispatched"
                )
            if time.monotonic() >= deadline:
                return fail(Status.FAILED, "timeout", "deadline before dispatch")
            phase = "execute"
            r = self.adapter.execute(q, deadline=deadline)  # exactly once
            if time.monotonic() >= deadline:
                return fail(
                    Status.UNKNOWN, "timeout", "late result; outcome not accepted"
                )
            phase = "normalize"
            if (
                not isinstance(r, EvaluationResponse)
                or type(r.turn_id) is not int
                or r.turn_id != q.turn_id
                or r.spec_version != VERSION
                or r.source is not source
            ):
                raise ValueError("mismatched envelope")
            if not isinstance(r.status, Status) or (r.status == Status.OK) != (
                r.error is None
            ):
                raise ValueError("invalid status/error")
            if r.error is not None and not isinstance(r.error, AdapterError):
                raise ValueError("invalid error")
            if r.error and (
                not isinstance(r.error.code, str)
                or not r.error.code
                or not isinstance(r.error.message, str)
                or r.error.phase not in ("preflight", "execute", "normalize")
            ):
                raise ValueError("invalid error fields")
            if r.status == Status.OK and not isinstance(r.output, str):
                raise ValueError("missing output")
            if r.output is not None and not isinstance(r.output, str):
                raise ValueError("invalid output")
            if r.trace_id is not None and (
                not c.trace or not isinstance(r.trace_id, str) or not r.trace_id
            ):
                raise ValueError("invalid trace pointer")
            json_object(r.extensions)
            return replace(r, duration_ms=(time.monotonic() - start) * 1000)
        except InvalidSession:
            return fail(Status.REJECTED, "invalid_session", "unknown or closed session")
        except NotDispatched:
            return fail(
                Status.FAILED, "not_dispatched", "target did not accept request"
            )
        except TimeoutError:
            return fail(
                Status.UNKNOWN if phase != "preflight" else Status.FAILED,
                "timeout",
                "deadline exceeded",
            )
        except (ValueError, CapabilityError) as e:
            if phase == "preflight":
                return fail(
                    Status.REJECTED,
                    "unsupported"
                    if isinstance(e, CapabilityError)
                    else "invalid_request",
                    str(e),
                )
            return fail(
                Status.UNKNOWN,
                "invalid_response" if phase == "normalize" else "execution_error",
                "outcome unverified",
            )
        except Exception:
            return fail(
                Status.FAILED if phase == "preflight" else Status.UNKNOWN,
                "unavailable" if phase == "preflight" else "outcome_unknown",
                "no verified result",
            )

    @contextmanager
    def session(self, *, isolated=False):
        c = check_caps(self.adapter.get_capabilities())
        if not c.sessions or (isolated and not c.isolated_sessions):
            raise CapabilityError("requested session capability unavailable")
        sid = self.adapter.create_session()
        try:
            yield sid
        except BaseException as exc:
            try:
                self.adapter.close_session(sid)
            except Exception:
                exc.add_note("session cleanup failed; reconcile ownership before reuse")
            raise
        else:
            self.adapter.close_session(sid)

    def reset(self, sid):
        if not check_caps(self.adapter.get_capabilities()).reset:
            raise CapabilityError("reset unsupported")
        self.adapter.reset_session(sid)

    def trace(
        self, trace_id: str, *, request: EvaluationRequest | None = None
    ) -> Trace:
        c = check_caps(self.adapter.get_capabilities())
        if not c.trace:
            raise CapabilityError("trace unsupported")
        t = self.adapter.get_trace(trace_id)
        if (
            not isinstance(t, Trace)
            or t.trace_id != trace_id
            or t.source is not c.source
        ):
            raise ValueError("invalid trace")
        if not isinstance(t.spans, tuple) or type(t.turn_id) is not int:
            raise ValueError("invalid trace envelope")
        if request and (t.run_id, t.case_id, t.turn_id, t.session_id) != (
            request.run_id,
            request.case_id,
            request.turn_id,
            request.session_id,
        ):
            raise ValueError("trace request mismatch")
        seen = set()
        for s in t.spans:
            if (
                not isinstance(s, Span)
                or not isinstance(s.name, str)
                or not s.name.strip()
                or not isinstance(s.span_id, str)
                or (s.parent_id is not None and not isinstance(s.parent_id, str))
            ):
                raise ValueError("invalid span identity")
            if (
                not s.span_id
                or s.span_id in seen
                or (s.parent_id is not None and s.parent_id not in seen)
            ):
                raise ValueError("invalid trace tree")
            if (
                s.state not in ("completed", "failed", "skipped", "unknown")
                or s.evidence not in ("observed", "missing")
                or (s.evidence == "missing" and (s.state != "unknown" or s.detail))
            ):
                raise ValueError("invalid evidence")
            if not isinstance(s.span_type, str) or not s.span_type.strip():
                raise ValueError("invalid span type")
            if s.duration_ms is not None and (
                type(s.duration_ms) not in (int, float)
                or not math.isfinite(s.duration_ms)
                or s.duration_ms < 0
                or s.evidence == "missing"
            ):
                raise ValueError("invalid span timing")
            if s.started_at is not None and (
                not isinstance(s.started_at, datetime)
                or s.started_at.utcoffset() is None
                or s.evidence == "missing"
            ):
                raise ValueError("invalid start time")
            json_object(s.detail)
            seen.add(s.span_id)
        return t
