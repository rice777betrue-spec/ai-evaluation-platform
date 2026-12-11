"""Shared resident discovery: project authorization, no manual evaluation windows."""

from dataclasses import asdict
from time import monotonic
from urllib.parse import urlsplit

from sqlalchemy import select

from app import models as m
from app.core.db import Session
from app.adapters.xiyue.bindings import Binding, BindingError, approved_runtime
from app.adapters.xiyue import protocol_v2 as p
from app.adapters.xiyue.transport import Channel


def is_resident(c):
    return bool(c and urlsplit(c.config.get("base_url", "")).path == "/eval/v2")


def make_binding(db, c, *, discovered=None, allow_unverified=False):
    t = db.get(m.Target, c.target_id)
    project = db.get(m.Project, c.project_id)
    credential = (
        db.get(m.ConnectionCredential, c.credential_id) if c.credential_id else None
    )
    if not c.enabled or project.archived:
        raise BindingError("连接已停用或项目已归档；历史报告仍可查看。")
    if not credential or credential.project_id != c.project_id:
        raise BindingError("请配置本项目的 mTLS 认证凭据。")
    version = discovered or (c.verified or {}).get("version") or {}
    manifest, profile = version.get("manifest", {}), version.get("profile")
    if not manifest and not allow_unverified:
        raise BindingError("请主动验证连接，自动获取设备实际版本；不需要测试窗口。")
    if manifest:
        p.checked(manifest, "manifest")
        p.claim(
            manifest["mode"] == t.adapter.split(".")[1] and manifest["load_verified"]
        )
        p.claim(approved_runtime(manifest["runtime_id"]), "实际运行库不受信任")
        p.checked(profile, "profile")
        p.claim(p.digest(profile) == manifest["profile_sha256"])
    config = c.config
    revision = config["revision"] + (
        ("-" + p.digest(manifest)[:16]) if manifest else ""
    )
    ident, ca = credential.public["fingerprint"], credential.public["ca_digest"]
    stamp = p.digest(
        [c.project_id, c.target_id, t.adapter, config, ident, ca, manifest, profile]
    )
    return Binding(
        c.project_id,
        c.target_id,
        t.adapter,
        t.name,
        config["environment"],
        revision,
        config["base_url"],
        "",
        "",
        "",
        ident,
        ca,
        stamp,
        manifest,
        config.get("suggested_timeout_ms"),
        credential_id=credential.id,
        profile=profile,
    )


def status(c):
    if not c.enabled:
        return "disabled", "已停用；历史评测仍可查看。"
    if not c.credential_id:
        return "draft", "请导入并选择本项目的 mTLS 认证凭据。"
    if not c.verified:
        return (
            "ready_to_check",
            "连接已保存；可验证常驻服务，无需测试窗口或预登记问题。",
        )
    return c.check_state, c.check_message


def check_exchange(b, method, route):
    """Check current ownership/configuration before DNS; never starts or stops services."""
    from app.services.connections import connection

    with Session() as db:
        c = connection(db, b.project_id, b.target_id)
        if not c or not is_resident(c):
            raise BindingError("连接已删除或协议已改变；未派发。")
        current = make_binding(db, c, allow_unverified=True)
        expected_revision = c.config["revision"] + (
            ("-" + p.digest(b.manifest)[:16]) if b.manifest else ""
        )
        if (
            current.identity,
            current.ca_digest,
            current.base_url,
            current.credential_id,
            current.environment,
        ) != (
            b.identity,
            b.ca_digest,
            b.base_url,
            b.credential_id,
            b.environment,
        ) or b.revision != expected_revision:
            raise BindingError("接入配置或认证凭据已变化；未派发。")
        if method != "GET" and not c.verified:
            raise BindingError("设备能力尚未验证；未派发。")
        if method != "GET" and not (
            route == "/sessions"
            or route == "/requests"
            or route.startswith("/sessions/")
            or route.startswith("/requests/")
            and route.endswith("/cancel")
        ):
            raise BindingError("不支持的设备操作。")


def discover(pid, tid, *, retire_idle=False):
    """Read-only verification; explicit task preparation may retire old idle sessions.

    All network work occurs outside platform write transactions. Verification never
    loads models, dispatches questions, or changes a device session.
    """
    from app.services.connections import connection
    from app.adapters.xiyue.resident import ResidentAdapter

    with Session() as db:
        c = connection(db, pid, tid)
        if not is_resident(c):
            return None
        config, credential_id, previous = dict(c.config), c.credential_id, c.verified
        b = make_binding(db, c, allow_unverified=True)
    channel = Channel(b)
    values = {}
    # Per-operation bounded metadata calls, not a model startup budget.
    for kind, route in [
        ("capabilities", "/capabilities"),
        ("health", "/health"),
        ("manifest", "/manifest"),
        ("profile", "/profile"),
    ]:
        code, data = channel.exchange("GET", route, deadline=monotonic() + 4)
        p.claim(code == 200, "常驻服务未返回可验证的状态；未发送测试问题")
        values[kind] = p.checked(data, kind)
    p.discovery(
        values["capabilities"],
        values["health"],
        values["manifest"],
        values["profile"],
        b.mode,
    )
    p.claim(approved_runtime(values["manifest"]["runtime_id"]), "实际运行库不受信任")
    code, historic = channel.exchange(
        "GET",
        "/manifests/" + values["manifest"]["manifest_id"],
        deadline=monotonic() + 4,
    )
    p.claim(code == 200 and historic == values["manifest"], "不可变运行清单核验失败")
    if previous and previous.get("version", {}).get("manifest") != values["manifest"]:
        # Do not replace a running plan; retire only known idle logical sessions.
        with Session() as db:
            active = db.scalar(
                select(m.Run.id).where(
                    m.Run.project_id == pid,
                    m.Run.target_id == tid,
                    m.Run.lifecycle.in_(
                        ["queued", "running", "pausing", "stopping", "paused"]
                    ),
                )
            )
        if active:
            raise BindingError("设备运行版本已变化；请先结束原版本任务，再开始新评测。")
        old = ResidentAdapter(b)
        old.reconcile()
        old.book.available()
        sessions = old.book.receipts()["sessions"]
        if sessions and not retire_idle:
            raise BindingError(
                "设备版本已变化，原逻辑会话尚未结束；开始新评测时会自动回收，连接验证不会关闭会话。"
            )
        for session in sessions:
            old.end_if_active(session["sid"])
    with Session.begin() as db:
        c = connection(db, pid, tid)
        if (
            not c
            or c.config != config
            or c.credential_id != credential_id
            or not c.enabled
        ):
            raise BindingError("连接检查期间配置已变化；请重新验证。")
        fresh = make_binding(db, c, discovered=values)
        # Check immutable manifest/identity records before publishing "verified".
        # These are local ledger writes only, never device requests under this transaction.
        adapter = ResidentAdapter(fresh)
        adapter.book.verify(values["capabilities"])
        caps = asdict(p.capabilities(values["capabilities"]))
        caps.update(
            versions=list(caps["versions"]),
            inference_parameters=sorted(caps["inference_parameters"]),
        )
        c.verified = dict(
            version=fresh.snapshot(),
            capabilities=caps,
            wire_capabilities=values["capabilities"],
            health=values["health"],
        )
        c.check_state = "verified"
        c.check_message = (
            "已连接常驻服务；设备正在处理其他请求，评测时会再次检查。"
            if values["health"]["resource_state"] == "busy"
            else "已连接常驻服务；可直接评测，无需测试窗口。"
        )
        c.checked_at = m.now()
    adapter.reconcile()
    return fresh.snapshot()


def prepare(db, pid, tid):
    from app.services.connections import connection

    if not is_resident(connection(db, pid, tid)):
        return
    # Call only before enqueue's BEGIN IMMEDIATE. No pending mutation may be discarded.
    if db.new or db.dirty or db.deleted:
        raise RuntimeError("Resident discovery must precede write admission")
    db.rollback()
    discover(pid, tid, retire_idle=True)
    db.expire_all()


def prepare_submission(db, pid, body):
    if db.scalar(
        select(m.Run.id).where(
            m.Run.project_id == pid, m.Run.client_key == body.client_key
        )
    ):
        return  # Existing durable submission, not permission to start a new operation.
    prepare(db, pid, body.target_id)
