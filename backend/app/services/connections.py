"""Web-authored connections. Configuration is inert; an operator-approved window gates I/O."""

from datetime import datetime, timezone
from hashlib import sha256
from urllib.parse import urlsplit
from sqlalchemy import select, inspect
from app import models as m
from app.core.db import Session
from app.adapters.xiyue.bindings import Binding, BindingError, approved_runtime
from app.adapters.xiyue.protocol import checked, digest
from app.services import connection_vault as vault


ADAPTERS = [
    dict(
        id="xiyue.model",
        name="西月 · 独立模型",
        mode="model",
        protocol="xy-eval/2",
        compatible_protocols=["xy-eval/2", "xy-eval/1"],
        authentication="mTLS",
        source="real",
    ),
    dict(
        id="xiyue.business",
        name="西月 · 完整业务",
        mode="business",
        protocol="xy-eval/2",
        compatible_protocols=["xy-eval/2", "xy-eval/1"],
        authentication="mTLS",
        source="real",
    ),
    dict(
        id="mock.llm",
        name="文本模型模拟器",
        mode="model",
        protocol="local",
        authentication="none",
        source="mock",
    ),
    dict(
        id="mock.business",
        name="业务模拟器",
        mode="business",
        protocol="local",
        authentication="none",
        source="mock",
    ),
    dict(
        id="mock.agent",
        name="Agent 模拟器",
        mode="agent",
        protocol="local",
        authentication="none",
        source="mock",
    ),
]


def fail(message):
    raise BindingError(message)


def validate_url(value):
    try:
        u = urlsplit(value)
        if (
            u.scheme != "https"
            or not u.hostname
            or u.path not in ("/eval/v1", "/eval/v2")
            or u.username is not None
            or u.password is not None
            or u.query
            or u.fragment
            or any(c in value for c in ("%", "?", "#", "\\"))
            or any(ord(c) <= 32 or ord(c) > 126 for c in value)
            or (u.port is not None and not 1 <= u.port <= 65535)
        ):
            raise ValueError()
    except ValueError:
        fail("设备地址应为 https://设备地址:端口/eval/v2（常驻服务）或 /eval/v1（旧版），不含账号、查询参数或片段。")


def at(value):
    v = datetime.fromisoformat(value)
    if v.tzinfo is None:
        raise ValueError("必须带时区")
    return v.astimezone(timezone.utc)


def connection(db, pid, tid):
    return db.scalar(
        select(m.ProductConnection).filter_by(project_id=pid, target_id=tid)
    )


def active_window(db, c):
    now = datetime.now(timezone.utc)
    windows = list(
        db.scalars(
            select(m.ConnectionWindow).filter_by(connection_id=c.id, state="approved")
        )
    )
    return next((w for w in windows if at(w.starts_at) <= now < at(w.ends_at)), None)


def status(db, c):
    from app.services import resident_connections as resident
    if resident.is_resident(c):
        return resident.status(c)
    w = active_window(db, c)
    t = db.get(m.Target, c.target_id)
    if t.adapter.startswith("mock."):
        return (
            ("verified", "本机模拟器；不代表真实设备")
            if c.enabled
            else ("disabled", "已停用")
        )
    if not c.enabled:
        return "disabled", "已停用；历史评测仍可查看。"
    if not c.credential_id:
        return "draft", "连接已保存；请在认证凭据中导入本项目专用客户端证书。"
    if not w:
        return (
            "waiting_window",
            "没有生效的设备授权窗口。可编辑配置、查看历史；请先申请测试窗口。",
        )
    if not c.verified or c.verified.get("window_id") != w.id:
        return "ready_to_check", "窗口已批准；请在设备完成隔离启动后点击“验证连接”。"
    return c.check_state, c.check_message


def public(db, c):
    t = db.get(m.Target, c.target_id)
    state, message = status(db, c)
    cred = db.get(m.ConnectionCredential, c.credential_id) if c.credential_id else None
    return dict(
        id=c.id,
        target_id=c.target_id,
        name=t.name,
        adapter=t.adapter,
        mode=next(a["mode"] for a in ADAPTERS if a["id"] == t.adapter),
        config=c.config,
        credential_id=c.credential_id,
        credential=credential_public(cred) if cred else None,
        enabled=c.enabled,
        state=state,
        message=message,
        verified=c.verified,
        checked_at=c.checked_at,
        updated_at=c.updated_at,
    )


def binding(pid, tid, adapter):
    with Session() as db:
        if not inspect(db.bind).has_table("product_connections"):
            return None
        c = connection(db, pid, tid)
        if c is None:
            return None
        t = db.get(m.Target, tid)
        if not c.enabled or t.adapter != adapter:
            fail("连接已停用或接入类型不符。")
        if db.get(m.Project, pid).archived:
            fail("项目已归档；只可查看历史。")
        from app.services import resident_connections as resident
        if resident.is_resident(c):
            return resident.make_binding(db, c)
        w = active_window(db, c)
        if not w:
            fail("未在已批准的设备测试窗口内；未连接设备。请在接入管理中申请窗口。")
        credential = (
            db.get(m.ConnectionCredential, c.credential_id) if c.credential_id else None
        )
        if not credential or credential.project_id != pid:
            fail("请先配置本项目的 mTLS 认证凭据。")
        mf = checked(w.evidence["manifest"], "manifest")
        if (
            mf["mode"] != adapter.split(".")[1]
            or not mf["load_verified"]
            or not approved_runtime(mf["runtime_id"])
        ):
            fail("运行清单与评测模式或已批准运行库不符。")
        config = c.config
        ca_digest = credential.public["ca_digest"]
        ident = credential.public["fingerprint"]
        revision = config["revision"] + "-" + w.id[:12]
        stamp = digest(
            [
                pid,
                tid,
                adapter,
                config["environment"],
                revision,
                config["base_url"],
                ident,
                ca_digest,
                config.get("suggested_timeout_ms"),
                mf,
            ]
        )
        return Binding(
            pid,
            tid,
            adapter,
            t.name,
            config["environment"],
            revision,
            config["base_url"],
            "",
            "",
            "",
            ident,
            ca_digest,
            stamp,
            mf,
            config.get("suggested_timeout_ms"),
            credential_id=credential.id,
            window_id=w.id,
        )


def window_for(db, b):
    c = connection(db, b.project_id, b.target_id)
    w = active_window(db, c) if c and c.enabled else None
    if not w or w.id != b.window_id or db.get(m.Project, b.project_id).archived:
        fail("设备测试窗口已结束、撤销或配置已变化；未派发。")
    return c, w


def admission(db, b, cases, batch):
    if b.resident:
        c = connection(db, b.project_id, b.target_id)
        if not c or not c.enabled or not c.verified or c.check_state != 'verified':
            fail('请先验证常驻服务的连接及实际能力。')
        return
    if not b.window_id:
        return
    c, w = window_for(db, b)
    if (
        not c.verified
        or c.verified.get("window_id") != w.id
        or c.check_state != "verified"
    ):
        fail("请先在本次授权窗口内主动验证连接，再发起评测。")
    if batch and not w.permissions["batch"]:
        fail("本窗口未批准数据集评测。")
    inputs = [turn for case in cases for turn in case["turns"]]
    allowed = w.permissions["allowed_inputs"]
    if allowed and any(x not in allowed for x in inputs):
        fail("测试问题不在本窗口批准范围内。")
    if (
        len(inputs) + len(w.dispatches.get("request", []))
        > w.permissions["max_requests"]
    ):
        fail("本窗口的测试问题预算不足；请申请新的范围，不能自动扩大发题。")


def guard_exchange(b, method, route, body, headers):
    """No DNS/TLS before this check. Conservatively reserve writes; never recycle failed keys."""
    if not b.window_id:
        return None
    with Session() as db:
        if method != "GET":
            from sqlalchemy import text

            db.execute(text("BEGIN IMMEDIATE"))
        c, w = window_for(db, b)
        if method != "GET":
            kind = (
                "request"
                if route == "/requests"
                else "create"
                if route == "/sessions"
                else "reset"
                if route.endswith("/reset")
                else "close"
                if method == "DELETE"
                else ""
            )
            if not kind:
                fail("未批准的设备写入操作。")
            if (
                c.check_state != "verified"
                or not c.verified
                or c.verified.get("window_id") != w.id
            ):
                fail("尚未通过本窗口的实际连接验证。")
            allowed = w.permissions["allowed_inputs"]
            if kind == "request" and allowed and body.get("input") not in allowed:
                fail("输入超出窗口批准范围。")
            ident = (headers or {}).get("Idempotency-Key")
            sent = dict(w.dispatches)
            keys = list(sent.get(kind, []))
            if not ident or ident in keys:
                fail("禁止重新派发原请求；请使用原编号只读对账。")
            if (
                len(keys)
                >= w.permissions["max_" + ("requests" if kind == "request" else kind)]
            ):
                fail("本窗口操作次数已用尽；未派发。")
            sent[kind] = keys + [ident]
            w.dispatches = sent
            db.commit()
        return max(0, (at(w.ends_at) - datetime.now(timezone.utc)).total_seconds())


def credential_context(b):
    with Session() as db:
        row = db.get(m.ConnectionCredential, b.credential_id)
        if (
            not row
            or row.project_id != b.project_id
            or row.public["fingerprint"] != b.identity
            or row.public["ca_digest"] != b.ca_digest
        ):
            fail("认证凭据已变化；未派发。")
        from app.services.certificates import managed
        if managed.reference(row):
            try:
                managed.resolve(row,binding=b)
            except (ValueError, OSError):
                fail('自动认证凭据不可用、已过期或权限不符；未派发。请查看接入管理中的续期状态。')
        return vault.context(row)


def credential_public(row):
    from app.services.certificates.managed import public
    return public(row)
