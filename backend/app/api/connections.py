"""Project-scoped web configuration; saving never probes or starts a product."""

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import sqlite3
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import Field
from sqlalchemy import select
from app import models as m, schemas as s
from app.api.routes import D, P, W, base, ok
from app.core.db import db_url
from app.core.limits import MAX_TIMEOUT
from app.repositories.scoped import one
from app.services import connections as c, connection_vault as vault, tasks
from app.adapters.registry import registry, PRODUCT_KEYS
from app.adapters.xiyue.protocol import checked
from app.adapters.xiyue.bindings import BindingError, approved_runtime
from app.adapters.xiyue.transport import Offline
from app.services.runs import capabilities

router = APIRouter(prefix="/api/v1")


def mutable(db, pid, tid):
    if db.scalar(
        select(m.Run.id).where(
            m.Run.project_id == pid,
            m.Run.target_id == tid,
            m.Run.lifecycle.in_(tasks.ACTIVE),
        )
    ):
        raise HTTPException(409, "该对象仍有活动任务；请先正常结束任务。")
    ledger = Path(str(db_url().database) + ".xiyue-ledger.sqlite3")
    if ledger.exists():
        with sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True) as book:
            owner = pid + ":" + tid
            from app.services.resident_connections import is_resident
            resident = is_resident(c.connection(db, pid, tid)) and book.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='request_resources'"
            ).fetchone()
            unresolved = "SELECT 1 FROM requests WHERE owner=? AND state IN ('sent','unknown')"
            if resident:
                unresolved = (
                    "SELECT 1 FROM requests r WHERE r.owner=? AND ("
                    "(r.state IN ('sent','unknown') AND NOT EXISTS "
                    "(SELECT 1 FROM request_resources x WHERE x.id=r.id AND x.owner=r.owner AND x.state='released')) "
                    "OR EXISTS (SELECT 1 FROM request_resources x WHERE x.id=r.id AND x.owner=r.owner AND x.state!='released'))"
                )
            for sql in (
                "SELECT 1 FROM sessions WHERE owner=? AND active=1",
                "SELECT 1 FROM controls WHERE owner=? AND state='open'",
                unresolved,
                "SELECT 1 FROM holds WHERE owner=?",
            ):
                if book.execute(sql, (owner,)).fetchone():
                    raise HTTPException(
                        409,
                        "此对象存在未关闭会话或未对账操作；请先按原编号处理，不可更换配置绕过。",
                    )


def public_credential(row):
    return dict(
        id=row.id, name=row.name, kind=row.kind, created_at=row.created_at, **c.credential_public(row)
    )


class CredentialIn(s.Named):
    ca: str = Field(min_length=1, max_length=65536, repr=False)
    cert: str = Field(min_length=1, max_length=65536, repr=False)
    key: str = Field(min_length=1, max_length=65536, repr=False)


@router.get(base + "/connection-adapters")
def adapters(p=P):
    return ok(c.ADAPTERS)


@router.get(base + "/connection-credentials")
def credentials(p=P, db=D):
    return ok(
        [
            public_credential(x)
            for x in db.scalars(
                select(m.ConnectionCredential).filter_by(project_id=p.id)
            )
        ]
    )


@router.post(base + "/connection-credentials", status_code=201)
def add_credential(body: CredentialIn, request: Request, p=W, db=D):
    # PEM private keys must not traverse an unencrypted remote browser connection.
    if request.url.scheme != "https" and request.client.host not in (
        "127.0.0.1",
        "::1",
        "testclient",
    ):
        raise HTTPException(403, "导入私钥须使用本机回环页面或 HTTPS。")
    try:
        public = vault.validate_mtls(body.ca, body.cert, body.key)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    for row in db.scalars(select(m.ConnectionCredential)):
        if public["fingerprint"] in (row.public["fingerprint"],c.credential_public(row)["fingerprint"]):
            if row.project_id != p.id:
                raise HTTPException(409, "此客户端证书已属于其他项目，请签发独立证书。")
            return ok(public_credential(row))
    public["ca_digest"] = sha256(body.ca.encode()).hexdigest()
    row = m.ConnectionCredential(
        project_id=p.id,
        name=body.name,
        kind="mtls",
        public=public,
        encrypted=vault.protect(p.id, dict(ca=body.ca, cert=body.cert, key=body.key)),
    )
    db.add(row)
    db.commit()
    return ok(public_credential(row))


@router.delete(base + "/connection-credentials/{ident}")
def delete_credential(ident: str, p=W, db=D):
    row = one(db, m.ConnectionCredential, p.id, ident)
    if db.scalar(select(m.ProductConnection.id).filter_by(credential_id=ident)):
        raise HTTPException(409, "凭据仍被连接引用；请先更换连接的凭据。")
    from app.services.certificates import managed
    if managed.reference(row):
        managed.store().revoke(managed.reference(row))
    db.delete(row)
    db.commit()
    return ok({"deleted": True})


class ConnectionIn(s.Named):
    adapter: s.Name
    base_url: str = Field(default="", max_length=2048)
    environment: str = Field(
        default="dedicated-eval",
        min_length=1,
        max_length=80,
        pattern=r"^[A-Za-z0-9_.:-]+$",
    )
    credential_id: s.Id | None = None
    suggested_timeout_ms: int = Field(default=30000, ge=1, le=MAX_TIMEOUT)
    enabled: bool = True


def save_connection(body, pid, db, row=None):
    if body.adapter not in {a["id"] for a in c.ADAPTERS}:
        raise HTTPException(422, "未安装此适配器")
    real = body.adapter in PRODUCT_KEYS
    if real:
        c.validate_url(body.base_url)
    if not real and (body.base_url or body.credential_id):
        raise HTTPException(422, "本机模拟器不接收远程地址或证书")
    if body.credential_id:
        one(db, m.ConnectionCredential, pid, body.credential_id)
        other = db.scalar(
            select(m.ProductConnection).where(
                m.ProductConnection.credential_id == body.credential_id
            )
        )
        if other and (not row or other.id != row.id):
            raise HTTPException(409, "每个真实评测对象必须使用独立客户端证书")
    if row:
        mutable(db, pid, row.target_id)
        target = one(db, m.Target, pid, row.target_id)
        if target.adapter != body.adapter:
            raise HTTPException(409, "已有对象不能更换适配器；请新增对象以保留历史含义")
        target.name = body.name
        for w in db.scalars(
            select(m.ConnectionWindow).filter_by(connection_id=row.id, state="approved")
        ):
            w.state = "revoked"
    else:
        target = m.Target(project_id=pid, name=body.name, adapter=body.adapter)
        db.add(target)
        db.flush()
        row = m.ProductConnection(project_id=pid, target_id=target.id)
        db.add(row)
    row.credential_id = body.credential_id
    row.enabled = body.enabled
    row.config = dict(
        base_url=body.base_url,
        environment=body.environment,
        revision="web-" + m.new_id()[:16],
        suggested_timeout_ms=body.suggested_timeout_ms,
    )
    row.check_state = "unverified"
    row.check_message = "配置已保存，尚未连接设备。"
    row.verified = None
    row.updated_at = m.now()
    db.commit()
    return row


@router.get(base + "/connections")
def connections(p=P, db=D):
    return ok(
        [
            c.public(db, row)
            for row in db.scalars(
                select(m.ProductConnection).filter_by(project_id=p.id)
            )
        ]
    )


@router.post(base + "/connections", status_code=201)
def create_connection(body: ConnectionIn, p=W, db=D):
    return ok(c.public(db, save_connection(body, p.id, db)))


@router.put(base + "/connections/{ident}")
def update_connection(ident: str, body: ConnectionIn, p=W, db=D):
    return ok(
        c.public(
            db,
            save_connection(body, p.id, db, one(db, m.ProductConnection, p.id, ident)),
        )
    )


@router.delete(base + "/connections/{ident}")
def delete_connection(ident: str, p=W, db=D):
    row = one(db, m.ProductConnection, p.id, ident)
    mutable(db, p.id, row.target_id)
    history = db.scalar(
        select(m.Run.id).filter_by(project_id=p.id, target_id=row.target_id)
    )
    windows = list(
        db.scalars(select(m.ConnectionWindow).filter_by(connection_id=ident))
    )
    if history or windows:
        row.enabled = False
        for w in windows:
            if w.state == "approved":
                w.state = "revoked"
        db.commit()
        return ok(
            {
                "deleted": False,
                "message": "对象已停用；关联的评测、会话及授权记录保留，不做级联删除。",
            }
        )
    target = db.get(m.Target, row.target_id)
    db.delete(row)
    db.flush()
    db.delete(target)
    db.commit()
    return ok({"deleted": True, "message": "已删除未使用的对象；未影响历史评测。"})


@router.post(base + "/connections/{ident}/verify")
def verify(ident: str, p=W, db=D):
    row = one(db, m.ProductConnection, p.id, ident)
    t = one(db, m.Target, p.id, row.target_id)
    if not row.enabled:
        raise HTTPException(409, "连接已停用")
    from app.services import resident_connections as resident
    if resident.is_resident(row):
        pid, tid = p.id, t.id
        db.rollback()
        try:
            resident.discover(pid, tid)
        except (ValueError, BindingError, Offline, TimeoutError) as exc:
            row = one(db, m.ProductConnection, pid, ident)
            row.check_state = 'failed'
            row.checked_at = m.now()
            row.check_message = str(exc) if isinstance(exc, BindingError) else '常驻服务连接未通过；请检查服务版本、双向证书和网络。未发送测试问题，不需要测试窗口。'
            db.commit()
            raise HTTPException(409, row.check_message) from None
        db.expire_all()
        return ok(c.public(db, one(db, m.ProductConnection, pid, ident)))
    try:
        with registry.lease_target(p.id, t.id, t.adapter) as adapter:
            if t.adapter in PRODUCT_KEYS:
                adapter.book.available()
                version = adapter.verify()
                caps = capabilities(adapter)
                wid = adapter.b.window_id
            else:
                version = None
                caps = capabilities(adapter)
                wid = None
            row.verified = dict(window_id=wid, version=version, capabilities=caps)
            row.check_state = "verified"
            row.check_message = "本次验证成功。状态是检查时的结果，不代表设备一直在线。"
            row.checked_at = m.now()
    except (ValueError, BindingError, Offline, TimeoutError) as exc:
        row.check_state = "failed"
        row.checked_at = m.now()
        row.check_message = (
            str(exc)
            if isinstance(exc, BindingError)
            else "连接未通过。请检查设备授权窗口、服务隔离就绪、双向证书、运行版本及网络；没有发送测试问题。"
        )
        db.commit()
        raise HTTPException(409, row.check_message) from None
    db.commit()
    return ok(c.public(db, row))


class WindowIn(s.Body):
    starts_at: str = Field(max_length=40)
    ends_at: str = Field(max_length=40)
    approval_reference: str = Field(min_length=1, max_length=300)
    device_window_id: str = Field(min_length=1, max_length=120)
    readiness_note: str = Field(min_length=1, max_length=800)
    manifest: dict
    max_requests: int = Field(default=1, ge=1, le=1000)
    max_create: int = Field(default=1, ge=1, le=1000)
    max_reset: int = Field(default=1, ge=0, le=1000)
    max_close: int = Field(default=1, ge=1, le=1000)
    batch: bool = False
    allowed_inputs: list[s.Input] = Field(default_factory=list, max_length=1000)


@router.get(base + "/connections/{ident}/windows")
def windows(ident: str, p=P, db=D):
    one(db, m.ProductConnection, p.id, ident)
    return ok(
        [
            dict(
                id=w.id,
                state=w.state,
                starts_at=w.starts_at,
                ends_at=w.ends_at,
                approval_reference=w.approval_reference,
                permissions=w.permissions,
                dispatches=w.dispatches,
                evidence=w.evidence,
            )
            for w in db.scalars(
                select(m.ConnectionWindow).filter_by(connection_id=ident)
            )
        ]
    )


@router.post(base + "/connections/{ident}/windows", status_code=201)
def approve_window(
    ident: str,
    body: WindowIn,
    p=W,
    db=D,
    x_eval_operator: str | None = Header(default=None),
):
    row = one(db, m.ProductConnection, p.id, ident)
    from app.services.resident_connections import is_resident
    if is_resident(row):
        raise HTTPException(409, '常驻服务无需人工测试窗口；请直接验证连接和提交评测。')
    if not vault.operator_valid(x_eval_operator):
        raise HTTPException(
            403, "批准设备窗口需要本机管理员凭据；项目令牌不能授予设备操作权限。"
        )
    row = one(db, m.ProductConnection, p.id, ident)
    mutable(db, p.id, row.target_id)
    if not row.enabled or not row.credential_id:
        raise HTTPException(409, "请先启用连接并配置专用证书")
    target = one(db, m.Target, p.id, row.target_id)
    try:
        start, end = c.at(body.starts_at), c.at(body.ends_at)
        if (
            not start < end
            or end <= datetime.now(timezone.utc)
            or (end - start).total_seconds() > 7200
        ):
            raise ValueError()
        manifest = checked(body.manifest, "manifest")
        if (
            manifest["mode"] != target.adapter.split(".")[1]
            or not manifest["load_verified"]
            or not approved_runtime(manifest["runtime_id"])
        ):
            raise ValueError()
    except ValueError:
        raise HTTPException(
            422, "窗口时间（最长两小时）、已加载清单、模式或运行库白名单无效"
        ) from None
    # One live reservation per connection, never silently replace another approval.
    if any(
        c.at(w.ends_at) > datetime.now(timezone.utc)
        for w in db.scalars(
            select(m.ConnectionWindow).filter_by(connection_id=ident, state="approved")
        )
    ):
        raise HTTPException(409, "此连接已有未结束窗口；先撤销旧窗口")
    permissions = body.model_dump(
        include={
            "max_requests",
            "max_create",
            "max_reset",
            "max_close",
            "batch",
            "allowed_inputs",
        }
    )
    w = m.ConnectionWindow(
        project_id=p.id,
        connection_id=ident,
        starts_at=start.isoformat(),
        ends_at=end.isoformat(),
        state="approved",
        approval_reference=body.approval_reference,
        approved_at=m.now(),
        permissions=permissions,
        evidence=dict(
            manifest=manifest,
            device_window_id=body.device_window_id,
            readiness_note=body.readiness_note,
        ),
        dispatches={},
    )
    row.verified = None
    row.check_state = "unverified"
    db.add(w)
    db.commit()
    return ok({"id": w.id, "message": "已保存窗口授权；尚未连接设备。请主动验证连接。"})


@router.post(base + "/connections/{ident}/windows/{wid}/revoke")
def revoke(ident: str, wid: str, p=W, db=D):
    one(db, m.ProductConnection, p.id, ident)
    w = one(db, m.ConnectionWindow, p.id, wid)
    if w.connection_id != ident:
        raise HTTPException(404, "Resource not found")
    w.state = "revoked"
    db.commit()
    return ok(
        {
            "message": "已停止后续设备请求。已派发操作须按原编号对账；此操作不会停止设备语音服务。"
        }
    )
