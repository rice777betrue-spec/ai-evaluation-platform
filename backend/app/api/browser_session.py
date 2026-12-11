"""Small same-origin browser convenience API. Bearer API clients are unchanged."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core.db import session
from app.services import browser_session as store

router = APIRouter(prefix="/api/v1/browser-session")
D = Depends(session)


class Selection(BaseModel):
    project_id: str = Field(max_length=32)


def result(value, db, response):
    response.headers["Cache-Control"] = "no-store"
    return {"data": store.public(value, db), "error": None}


@router.get("")
def restore(request: Request, response: Response, db=D):
    return result(store.read(request, db), db, response)


@router.post("/remember")
def remember(request: Request, response: Response, db=D):
    store.same_origin(request)
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(401, "Project token required")
    token = header[7:]
    p = store.bearer_project(token, db)
    value = store.read(request, db)
    value["grants"][p.id] = token
    value["selected"] = p.id
    store.write(request, response, value)
    return result(value, db, response)


@router.post("/select")
def select_project(body: Selection, request: Request, response: Response, db=D):
    store.same_origin(request)
    value = store.read(request, db)
    if body.project_id and body.project_id not in value["grants"]:
        raise HTTPException(401, "请先授权此项目。")
    value["selected"] = body.project_id
    store.write(request, response, value)
    return result(value, db, response)


@router.delete("")
def forget(body: Selection, request: Request, response: Response, db=D):
    store.same_origin(request)
    value = store.read(request, db)
    value["grants"].pop(body.project_id, None)
    if value["selected"] not in value["grants"]:
        value["selected"] = next(iter(value["grants"]), "")
    store.write(request, response, value)
    return result(value, db, response)


@router.post("/export")
def export(body: Selection, request: Request, response: Response, db=D):
    # Only explicit user download exposes a token; never restore it into JS state.
    store.same_origin(request)
    value = store.read(request, db)
    if body.project_id not in value["grants"]:
        raise HTTPException(401, "请先授权此项目。")
    from app.models import Project
    p = db.get(Project, body.project_id)
    response.headers["Cache-Control"] = "no-store"
    return {"data": dict(origin=store.origin(request), project_id=p.id, name=p.name,
                         token=value["grants"][p.id]), "error": None}
