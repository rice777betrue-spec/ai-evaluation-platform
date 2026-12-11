"""Origin-bound remembered project access; tokens never enter browser storage.

This cookie remembers existing grants, not new permissions. Every use checks the
current project token hash, including revocation, deletion and archive checks in
the normal API dependencies. No device/session/evaluation policy is changed.
"""
import json
from hashlib import sha256

from cryptography.fernet import InvalidToken
from fastapi import HTTPException, Request, Response
from sqlalchemy import select

from app import models as m
from app.services.connection_vault import cipher

TTL = 7 * 24 * 60 * 60
PURPOSE = "remembered-project-access-v1"


def origin(request: Request):
    return str(request.base_url).rstrip("/")


def cookie_name(request):
    # Cookies are not port-scoped. Prevent daily/test instances sharing a name.
    return "ae_projects_" + sha256(origin(request).encode()).hexdigest()[:16]


def same_origin(request):
    if request.headers.get("origin") != origin(request) or request.headers.get(
        "sec-fetch-site", "same-origin"
    ) not in ("same-origin", "none"):
        raise HTTPException(403, "请从当前中台页面操作；跨站请求未获授权。")


def read(request, db):
    raw = request.cookies.get(cookie_name(request))
    value = {"grants": {}, "selected": "", "expired": False}
    if not raw:
        return value
    try:
        data = json.loads(cipher().decrypt(raw.encode(), ttl=TTL))
        if data.get("purpose") != PURPOSE or data.get("origin") != origin(request):
            raise ValueError()
        grants = data["grants"]
        if not isinstance(grants, dict) or len(grants) > 32:
            raise ValueError()
        for pid, token in grants.items():
            if not isinstance(token, str):
                raise ValueError()
            p = db.get(m.Project, pid)
            if p and p.token_hash == sha256(token.encode()).hexdigest():
                value["grants"][pid] = token
        selected = data.get("selected", "")
        value["selected"] = selected if selected in value["grants"] else ""
        value["expired"] = len(value["grants"]) != len(grants)
    except (InvalidToken, ValueError, KeyError, TypeError):
        value["expired"] = True
    return value


def public(value, db):
    return {
        "projects": [dict(id=p.id, name=p.name, archived=p.archived, token="")
                     for pid in value["grants"] if (p := db.get(m.Project, pid))],
        "selected": value["selected"],
        "expired": value["expired"],
    }


def write(request, response: Response, value):
    response.headers["Cache-Control"] = "no-store"
    if not value["grants"]:
        response.delete_cookie(cookie_name(request), path="/api/v1", httponly=True,
                               secure=request.url.scheme == "https", samesite="strict")
        return
    payload = {"purpose": PURPOSE, "origin": origin(request),
               "grants": value["grants"], "selected": value["selected"]}
    encrypted = cipher().encrypt(json.dumps(payload).encode()).decode()
    if len(encrypted) > 3600:
        raise HTTPException(409, "本浏览器记住的项目已达容量上限。请先保存访问凭据，再忘记不常用项目后重试。")
    response.set_cookie(cookie_name(request), encrypted, max_age=TTL,
                        path="/api/v1", httponly=True,
                        secure=request.url.scheme == "https", samesite="strict")


def project_for_request(request, db):
    # Some existing health GETs can probe an adapter. A same-site, different-port
    # page must not trigger them using the browser's automatic cookie authority.
    if request.headers.get("sec-fetch-site") in ("cross-site", "same-site") or (
        request.headers.get("origin") and request.headers["origin"] != origin(request)
    ):
        raise HTTPException(403, "请从当前中台页面操作；跨站请求未获授权。")
    value = read(request, db)
    pid = request.path_params.get("pid") or value["selected"]
    if pid not in value["grants"]:
        raise HTTPException(401, "项目授权已过期或尚未授权，请在项目管理中导入访问凭据。")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        same_origin(request)
    return db.get(m.Project, pid)


def bearer_project(token, db):
    p = db.scalar(select(m.Project).filter_by(token_hash=sha256(token.encode()).hexdigest()))
    if not p:
        raise HTTPException(401, "Invalid project token")
    return p
