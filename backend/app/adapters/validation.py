import math
from app.adapters.contract import (
    AdapterCapabilities,
    CapabilityError,
    Mode,
    Source,
    VERSION,
)


def json_object(value):
    def check(v):
        if v is None or type(v) in (bool, int, str):
            return
        if type(v) is float and math.isfinite(v):
            return
        if type(v) is list:
            for x in v:
                check(x)
            return
        if type(v) is dict and all(type(k) is str for k in v):
            for x in v.values():
                check(x)
            return
        raise ValueError("invalid JSON value")

    if type(value) is not dict:
        raise ValueError("expected JSON object")
    check(value)


def check_caps(c):
    if (
        not isinstance(c, AdapterCapabilities)
        or not isinstance(c.mode, Mode)
        or not isinstance(c.source, Source)
        or c.source == Source.UNVERIFIED
    ):
        raise ValueError("invalid capability descriptor")
    if any(
        type(v) is not bool
        for v in (
            c.sessions,
            c.reset,
            c.isolated_sessions,
            c.trace,
            c.system_prompt,
            c.may_have_side_effects,
        )
    ):
        raise ValueError("capability flags must be boolean")
    if not isinstance(c.inference_parameters, frozenset) or not all(
        isinstance(k, str) and k for k in c.inference_parameters
    ):
        raise ValueError("invalid inference parameter names")
    if not isinstance(c.versions, tuple) or not all(
        isinstance(v, str) and v for v in c.versions
    ):
        raise ValueError("invalid versions")
    if VERSION not in c.versions:
        raise CapabilityError("incompatible version")
    if (c.reset or c.isolated_sessions) and not c.sessions:
        raise ValueError("sessions required")
    if c.mode == Mode.BUSINESS and (c.system_prompt or c.inference_parameters):
        raise ValueError("business configuration must be fixed")
    return c


def preflight(q, c):
    if q.spec_version != VERSION or VERSION not in c.versions:
        raise CapabilityError("incompatible version")
    if not all(type(x) is str and x.strip() for x in [q.run_id, q.case_id, q.input]):
        raise ValueError("empty or invalid text")
    if type(q.turn_id) is not int or q.turn_id < 1:
        raise ValueError("invalid turn_id")
    if type(q.timeout_ms) is not int or not 1 <= q.timeout_ms <= 86400000:
        raise ValueError("invalid timeout_ms")
    if type(q.require_trace) is not bool or type(q.require_isolation) is not bool:
        raise ValueError("invalid flags")
    if q.session_id is not None:
        if not isinstance(q.session_id, str) or not q.session_id.strip():
            raise ValueError("invalid session_id")
        if not c.sessions:
            raise CapabilityError("sessions unsupported")
    if q.require_isolation and (not q.session_id or not c.isolated_sessions):
        raise CapabilityError("isolated session required")
    if q.require_trace and not c.trace:
        raise CapabilityError("trace unsupported")
    json_object(q.config)
    json_object(q.extensions)
    if c.mode == Mode.BUSINESS and q.config:
        raise CapabilityError("business configuration is immutable")
    if set(q.config) - {"system_prompt", "inference"}:
        raise ValueError("unknown configuration key")
    if "system_prompt" in q.config:
        if not c.system_prompt:
            raise CapabilityError("system prompt unsupported")
        if type(q.config["system_prompt"]) is not str:
            raise ValueError("invalid system prompt")
    if "inference" in q.config:
        params = q.config["inference"]
        json_object(params)
        if not c.inference_parameters or set(params) - c.inference_parameters:
            raise CapabilityError("unsupported inference parameter")
        if any(type(v) not in (int, float) for v in params.values()):
            raise ValueError("invalid inference value")
        if "max_tokens" in params and (
            type(params["max_tokens"]) is not int or params["max_tokens"] < 1
        ):
            raise ValueError("max_tokens must be a positive integer")
        if "temperature" in params and params["temperature"] < 0:
            raise ValueError("temperature must be nonnegative")
