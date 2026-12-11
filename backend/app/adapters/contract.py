"""Protocol-independent, synchronous SDD-001 adapter contract. Python >=3.11."""

from __future__ import annotations
from datetime import datetime
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

VERSION = "0.1"
JSON = dict[str, Any]  # Object fields must be finite JSON on the wire.


class Mode(StrEnum):
    MODEL = "model"
    BUSINESS = "business"
    AGENT = "agent"


class Source(StrEnum):
    MOCK = "mock"
    REAL = "real"
    UNVERIFIED = "unverified"


class Status(StrEnum):
    OK = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class AdapterCapabilities:
    mode: Mode
    source: Source
    sessions: bool = False
    isolated_sessions: bool = False
    reset: bool = False
    trace: bool = False
    system_prompt: bool = False
    inference_parameters: frozenset[str] = frozenset()
    versions: tuple[str, ...] = (VERSION,)
    # Includes persistent writes, tool calls, or changing conversation state.
    may_have_side_effects: bool = True


@dataclass(frozen=True)
class EvaluationRequest:
    run_id: str
    case_id: str
    turn_id: int
    input: str
    session_id: str | None = None
    config: JSON = field(default_factory=dict)
    timeout_ms: int = 1000
    spec_version: str = VERSION
    require_isolation: bool = False
    require_trace: bool = False
    extensions: JSON = field(default_factory=dict)


@dataclass(frozen=True)
class AdapterError:
    code: str
    message: str
    phase: Literal["preflight", "execute", "normalize"]


@dataclass(frozen=True)
class EvaluationResponse:
    spec_version: str
    turn_id: int
    status: Status
    output: str | None
    duration_ms: float | None
    source: Source
    trace_id: str | None = None
    extensions: JSON = field(default_factory=dict)
    error: AdapterError | None = None


@dataclass(frozen=True)
class Span:
    span_id: str
    parent_id: str | None
    name: str
    state: Literal["completed", "failed", "skipped", "unknown"]
    evidence: Literal["observed", "missing"]
    detail: JSON = field(default_factory=dict)
    span_type: str = "unknown"
    started_at: datetime | None = None
    duration_ms: float | None = None


@dataclass(frozen=True)
class Trace:
    trace_id: str
    run_id: str
    case_id: str
    turn_id: int
    source: Source
    spans: tuple[Span, ...]
    session_id: str | None = None


class CapabilityError(Exception):
    pass


class NotDispatched(Exception):
    """Adapter can prove no target accepted the request."""


class InvalidSession(NotDispatched):
    pass


class Adapter(ABC):
    @abstractmethod
    def get_capabilities(self) -> AdapterCapabilities: ...
    @abstractmethod
    def health_check(self) -> bool: ...
    @abstractmethod
    def execute(
        self, request: EvaluationRequest, *, deadline: float
    ) -> EvaluationResponse:
        """deadline is absolute time.monotonic() in this process."""

    def close(self) -> None:
        """Release instance resources (default: none)."""

    def create_session(self) -> str:
        raise CapabilityError("sessions unsupported")

    def reset_session(self, session_id: str) -> None:
        raise CapabilityError("reset unsupported")

    def get_trace(self, trace_id: str) -> Trace:
        raise CapabilityError("trace unsupported")

    def close_session(self, session_id: str) -> None:
        raise CapabilityError("sessions unsupported")
