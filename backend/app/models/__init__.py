from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import (
    Boolean,
    Column,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def new_id():
    return uuid4().hex


def now():
    return datetime.now(timezone.utc).isoformat()


def text():
    return Column(String, nullable=False)


def doc():
    return Column(JSON, nullable=False)


class Identity:
    id = Column(String, primary_key=True, default=new_id)


class Scoped(Identity):
    project_id = Column(String, ForeignKey("projects.id"), nullable=False, index=True)


def ref(column, parent):
    return ForeignKeyConstraint(
        ["project_id", column], [parent + ".project_id", parent + ".id"]
    )


def scoped(*constraints):
    return (UniqueConstraint("project_id", "id"), *constraints)


class Project(Identity, Base):
    __tablename__ = "projects"
    profile = Column(JSON)
    judge_settings=Column(JSON)
    name = text()
    token_hash = Column(String, nullable=False, unique=True)
    archived = Column(Boolean, nullable=False, default=False)


class Target(Scoped, Base):
    __tablename__ = "targets"
    __table_args__ = scoped()
    name = text()
    adapter = text()


class ConnectionCredential(Scoped, Base):
    __tablename__ = 'connection_credentials'
    __table_args__ = scoped()
    name = text()
    kind = text()
    public = doc()
    encrypted = text()
    created_at = Column(String, default=now, nullable=False)


class ProductConnection(Scoped, Base):
    __tablename__ = 'product_connections'
    __table_args__ = scoped(ref('target_id', 'targets'), ref('credential_id', 'connection_credentials'), UniqueConstraint('target_id'))
    target_id = text()
    credential_id = Column(String)
    config = doc()
    enabled = Column(Boolean, nullable=False, default=True)
    verified = Column(JSON)
    check_state = Column(String, nullable=False, default='unverified')
    check_message = Column(String, nullable=False, default='尚未验证连接')
    checked_at = Column(String)
    updated_at = Column(String, default=now, nullable=False)


class ConnectionWindow(Scoped, Base):
    __tablename__ = 'connection_windows'
    __table_args__ = scoped(ref('connection_id', 'product_connections'))
    connection_id = text()
    starts_at = text()
    ends_at = text()
    state = text()
    approval_reference = text()
    approved_at = Column(String)
    permissions = doc()
    evidence = doc()
    dispatches = doc()


class Dataset(Scoped, Base):
    __tablename__ = "datasets"
    __table_args__ = scoped()
    name = text()


class DatasetVersion(Scoped, Base):
    __tablename__ = "dataset_versions"
    __table_args__ = scoped(
        ref("dataset_id", "datasets"), UniqueConstraint("dataset_id", "number")
    )
    dataset_id = text()
    number = Column(Integer, nullable=False)


class TestCase(Scoped, Base):
    spec = Column(JSON)
    category=Column(String,nullable=True)
    __tablename__ = "test_cases"
    __table_args__ = scoped(ref("version_id", "dataset_versions"))
    version_id = text()
    name = text()
    turns = doc()
    references=Column(JSON)


class Metric(Scoped, Base):
    __tablename__ = "metrics"
    draft = Column(JSON)
    __table_args__ = scoped()
    name = text()


class MetricVersion(Scoped, Base):
    __tablename__ = "metric_versions"
    __table_args__ = scoped(
        ref("metric_id", "metrics"), UniqueConstraint("metric_id", "number")
    )
    metric_id = text()
    number = Column(Integer, nullable=False)
    rule = doc()


class Run(Scoped, Base):
    __tablename__ = "runs"
    __table_args__ = scoped(ref("target_id", "targets"), UniqueConstraint("project_id", "client_key", name="uq_run_client_key"))
    client_key = Column(String)
    request_hash = Column(String)
    lifecycle = Column(String, nullable=False, server_default="completed")
    target_id = text()
    created_at = Column(String, default=now, nullable=False)
    execution = text()
    assessment = text()
    snapshot = doc()
    source = text()


class CaseResult(Scoped, Base):
    __tablename__ = "case_results"
    __table_args__ = scoped(
        ref("run_id", "runs"), ref("case_id", "test_cases")
    )
    run_id = text()
    case_id = Column(String)
    execution = text()
    assessment = text()


class TurnResult(Scoped, Base):
    __tablename__ = "turn_results"
    __table_args__ = scoped(
        ref("case_result_id", "case_results"),
        UniqueConstraint("case_result_id", "turn_id"),
    )
    material_snapshot=Column(JSON)
    case_result_id = text()
    turn_id = Column(Integer, nullable=False)
    execution = text()
    output = Column(String)
    source = text()
    duration_ms = Column(Float)
    error = Column(JSON)
    extensions = doc()
    evidence = text()


class MetricResult(Scoped, Base):
    __tablename__ = "metric_results"
    __table_args__ = scoped(
        ref("turn_result_id", "turn_results"),
        ref("metric_version_id", "metric_versions"),
        UniqueConstraint("turn_result_id", "metric_version_id"),
    )
    turn_result_id = text()
    metric_version_id = text()
    status = text()
    reason = text()
    provider = Column(String)
    judge_config = Column(JSON)
    score = Column(Float)
    duration_ms = Column(Float)
    error_code = Column(String)


class TraceRow(Scoped, Base):
    __tablename__ = "traces"
    __table_args__ = scoped(
        ref("turn_result_id", "turn_results"), UniqueConstraint("turn_result_id")
    )
    turn_result_id = text()
    adapter_trace_id = text()
    source = text()
    run_id = text()
    case_id = text()
    turn_id = Column(Integer, nullable=False)


class SpanRow(Scoped, Base):
    __tablename__ = "spans"
    __table_args__ = scoped(
        ref("trace_id", "traces"),
        UniqueConstraint("trace_id", "span_id"),
        ForeignKeyConstraint(
            ["trace_id", "parent_id"], ["spans.trace_id", "spans.span_id"]
        ),
    )
    trace_id = text()
    span_id = text()
    parent_id = Column(String)
    name = text()
    span_type = text()
    state = text()
    evidence = text()
    detail = doc()
    started_at = Column(String)
    duration_ms = Column(Float)

class Prompt(Scoped, Base):
    __tablename__='prompts'
    __table_args__=scoped()
    name=text()
    draft=Column(String)

class PromptVersion(Scoped, Base):
    __tablename__='prompt_versions'
    __table_args__=scoped(ref('prompt_id','prompts'),UniqueConstraint('prompt_id','number'))
    prompt_id=text()
    number=Column(Integer,nullable=False)
    content=text()

class Experiment(Scoped, Base):
    __tablename__ = 'experiments'
    __table_args__ = scoped(ref('run_id','runs'), UniqueConstraint('project_id','pair_key','arm'))
    name = text()
    run_id = text()
    variable = text()
    business_version = Column(String)
    pair_key = Column(String)
    arm = Column(String)
    signature = Column(String)
    frozen = Column(JSON)
    created_at = Column(String, default=now, nullable=False)

class FailureCase(Scoped, Base):
    __tablename__='failure_cases'
    __table_args__=scoped(ref('result_id','case_results'),ref('regression_case_id','test_cases'), UniqueConstraint('project_id','result_id'))
    result_id=text()
    regression_case_id=Column(String)
    original=doc()
    state=text()
    hypothesis=text()
    verified_cause=text()
    verification=text()
    created_at=Column(String,default=now,nullable=False)

class Regression(Scoped, Base):
    __tablename__='regressions'
    __table_args__=scoped(ref('failure_id','failure_cases'),ref('run_id','runs'),UniqueConstraint('project_id','failure_id','client_key'))
    failure_id=text()
    run_id=text()
    client_key=text()
    signature=text()
    created_at=Column(String,default=now,nullable=False)
