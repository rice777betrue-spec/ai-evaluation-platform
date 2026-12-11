from typing import Annotated, Generic, Literal, TypeVar
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
import regex
from app.core.limits import MAX_CASES, MAX_TIMEOUT

T = TypeVar("T")
Name = Annotated[str, Field(min_length=1, max_length=120, pattern=r"\S")]
Id = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
Input = Annotated[str, Field(min_length=1, max_length=16000, pattern=r"\S")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Problem(BaseModel):
    code: str
    message: str


class Failure(BaseModel):
    data: None = None
    error: Problem


class OK(BaseModel, Generic[T]):
    data: T
    error: None = None


class Named(Body):
    name: Name


class TargetIn(Named):
    adapter: Name
    binding_id: str | None = Field(default=None,pattern=r"^[0-9a-f]{32}$")


Category = Literal['业务路由','模型能力','Prompt 效果','记忆能力','多轮对话']

class CaseSpec(Body):
    entry: Literal['any','business','model','agent'] = 'any'
    tags: list[Name] = Field(default_factory=list,max_length=24)
    metric_version_ids: list[Id] = Field(default_factory=list,max_length=32)
    initial_state: str = Field(default='',max_length=2000)

    @model_validator(mode='after')
    def unique(self):
        if len(set(self.metric_version_ids)) != len(self.metric_version_ids):
            raise ValueError('Duplicate metric versions')
        return self


class CaseIn(Named):
    spec: CaseSpec | None = None
    category: Category | None = None
    references:list[Input | None] | None=Field(default=None,max_length=32)

    @model_validator(mode='after')
    def aligned(self):
        if self.references is not None and len(self.references)!=len(self.turns): raise ValueError('One optional reference per turn required')
        return self
    turns: list[Input] = Field(min_length=1, max_length=32)


class SaveInstant(Named):
    dataset_id: Id


class Publish(Body):
    base_number: int | None = Field(default=None, ge=0)
    cases: list[CaseIn] = Field(max_length=MAX_CASES)


class Rule(Body):
    materials:list[Literal['reference','history','evidence']]=Field(default_factory=list,max_length=3)
    kind: Literal[
        "exact", "not_equal", "boolean", "number_ge", "number_le", "contains", "not_contains", "regex", "field_exists", "behavior", "ai_geval"
    ]
    threshold: float | None = Field(default=None, ge=0, le=1)
    value: str = Field(max_length=1000)
    state: Literal["completed", "failed", "skipped"] | None = None
    critical: bool = False
    turn: int | None = Field(default=None, ge=1, le=32)

    @model_validator(mode="after")
    def well_formed(self):
        if self.materials and (self.kind!='ai_geval' or len(set(self.materials))!=len(self.materials)): raise ValueError('Invalid AI material selection')
        if self.kind == "ai_geval" and (self.threshold is None or not self.value.strip()):
            raise ValueError("AI metrics require criteria and a threshold")
        if self.kind != "ai_geval" and self.threshold is not None:
            raise ValueError("threshold applies only to AI metrics")
        if (self.kind == "behavior") != (self.state is not None):
            raise ValueError("state only and always for behavior")
        if (
            self.kind in ("behavior", "contains", "not_contains", "regex")
            and not self.value
        ):
            raise ValueError("empty operand")
        if self.kind == "field_exists" and (
            not self.value.startswith("/") or regex.search(r"~(?![01])", self.value)
        ):
            raise ValueError("expected absolute JSON pointer")
        if self.kind == 'boolean' and self.value not in ('true','false'): raise ValueError('Expected true or false')
        if self.kind in ('number_ge','number_le'):
            from decimal import Decimal, InvalidOperation
            try: finite=Decimal(self.value).is_finite()
            except InvalidOperation: finite=False
            if not finite: raise ValueError('Expected finite numeric threshold')
        if self.kind == "regex":
            try:
                regex.compile(self.value)
            except regex.error as exc:
                raise ValueError("invalid regex") from exc
        return self


class MetricIn(Named):
    rule: Rule


class Submit(Body):
    target_id: Id
    case_id: Id
    metric_version_ids: list[Id] = Field(min_length=1, max_length=32)
    config: dict[str, JsonValue] = Field(default_factory=dict)
    timeout_ms: int = Field(default=1000, ge=1, le=MAX_TIMEOUT)
    require_trace: bool = False
    require_isolation: bool = False

    @model_validator(mode="after")
    def unique_metrics(self):
        if len(set(self.metric_version_ids)) != len(self.metric_version_ids):
            raise ValueError("duplicate metric version")
        return self


class View(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str


class ProjectProfile(Body):
    description: str = Field(default='',max_length=2000)
    project_type: str = Field(default='',max_length=120)
    target_id: Id | None = None
    dataset_id: Id | None = None
    dataset_version_id: Id | None = None
    metric_version_id: Id | None = None
    prompt_version_id: Id | None = None


class ProjectOut(View):
    name: str
    archived: bool


class Created(ProjectOut):
    token: str


class Owned(View):
    project_id: str


class TargetOut(Owned):
    name: str
    adapter: str


class DatasetOut(Owned):
    name: str


class CaseOut(Owned):
    spec: CaseSpec | None = None
    category: Category | None = None
    references:list[str | None] | None=None
    name: str
    turns: list[str]
    version_id: str


class VersionOut(Owned):
    dataset_id: str
    number: int


class Published(VersionOut):
    cases: list[CaseOut]


class MetricOut(Owned):
    name: str


class MetricVersionOut(Owned):
    metric_id: str
    number: int
    rule: Rule


class RunOut(Owned):
    lifecycle: str
    target_id: str
    created_at: str
    execution: str
    assessment: str
    source: str
    snapshot: dict


class CaseResultOut(Owned):
    run_id: str
    case_id: str | None
    execution: str
    assessment: str


class ScoreOut(Owned):
    provider: str | None
    judge_config: dict | None
    score: float | None
    duration_ms: float | None
    error_code: str | None
    metric_version_id: str
    turn_result_id: str
    status: str
    reason: str


class TraceOut(Owned):
    turn_result_id: str
    adapter_trace_id: str
    source: str
    run_id: str
    case_id: str
    turn_id: int


class SpanOut(Owned):
    trace_id: str
    span_id: str
    parent_id: str | None
    name: str
    span_type: str
    state: str
    evidence: str
    detail: dict
    started_at: str | None
    duration_ms: float | None


class TurnOut(Owned):
    case_result_id: str
    turn_id: int
    execution: str
    output: str | None
    source: str
    duration_ms: float | None
    error: dict | None
    extensions: dict
    evidence: str
    scores: list[ScoreOut]
    trace: TraceOut | None


class CaseDetail(CaseResultOut):
    turns: list[TurnOut]


class Task(Body):
    session_mode: Literal["single", "multi"] | None = None
    prompt_version_id: Id | None = None
    client_key: Annotated[str, Field(min_length=1, max_length=128)]
    target_id: Id
    dataset_version_id: Id | None = None
    case_ids: list[Id] | None = Field(default=None, min_length=1, max_length=MAX_CASES)
    input: Input | None = None
    previous_run_id: Id | None = None
    metric_version_ids: list[Id] = Field(default_factory=list, max_length=32)
    config: dict[str, JsonValue] = Field(default_factory=dict)
    timeout_ms: int = Field(default=1000, ge=1, le=MAX_TIMEOUT)
    require_trace: bool = False

    @model_validator(mode='after')
    def selection(self):
        if (self.input is None) == (self.dataset_version_id is None):
            raise ValueError('select input or dataset version')
        if (self.case_ids and self.input) or (self.previous_run_id and not self.input):
            raise ValueError('invalid case or conversation selection')
        for values in (self.metric_version_ids, self.case_ids or []):
            if len(set(values)) != len(values):
                raise ValueError('duplicate selection')
        return self


class Reevaluate(Body):
    client_key: Annotated[str, Field(min_length=1, max_length=128)]
    selection: Literal['regression','safe_errors']


class Rescore(Body):
    metric_version_id: Id
