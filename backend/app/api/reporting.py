from typing import Literal
from fastapi import APIRouter, Response
from app.api.experiments import comparison
from app.api.routes import P, W, D, ok
from app.services.reports import report
from app.services import exports, summary
import json
from app.api.routes import base

router = APIRouter(prefix="/api/v1" + base, tags=["评测报告"])


@router.get("/reports/tasks/{rid}")
def task_report(rid: str, p=P, db=D):
    return ok(report(db, p.id, rid))


def download(value, fmt):
    enc, mime = {
        "pdf": (exports.pdf, "application/pdf"),
        "xlsx": (
            exports.excel,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        "json": (
            lambda d: json.dumps(d, ensure_ascii=False, indent=2).encode(),
            "application/json",
        ),
    }[fmt]
    return Response(
        enc(value),
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{value["kind"]}-report.{fmt}"',
            "Cache-Control": "no-store",
        },
    )


EXPORT_RESPONSES = {
    200: {
        "description": "Attachment in the requested format",
        "content": {
            "application/json": {"schema": {"type": "object"}},
            **{
                mime: {"schema": {"type": "string", "format": "binary"}}
                for mime in (
                    "application/pdf",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        },
    }
}


@router.get(
    "/reports/tasks/{rid}/export/{fmt}",
    response_class=Response,
    responses=EXPORT_RESPONSES,
)
def task_export(rid: str, fmt: Literal["pdf", "xlsx", "json"], p=P, db=D):
    return download(report(db, p.id, rid), fmt)


@router.get(
    "/reports/comparisons/{left}/{right}/export/{fmt}",
    response_class=Response,
    responses=EXPORT_RESPONSES,
)
def comparison_export(
    left: str, right: str, fmt: Literal["pdf", "xlsx", "json"], p=P, db=D
):
    return download(comparison(db, p.id, left, right), fmt)


@router.post("/reports/tasks/{rid}/summary")
def task_summary(rid: str, p=W, db=D):
    return ok(summary.summarize(db, p.id, report(db, p.id, rid)))


@router.post("/reports/comparisons/{left}/{right}/summary")
def comparison_summary(left: str, right: str, p=W, db=D):
    return ok(summary.summarize(db, p.id, comparison(db, p.id, left, right)))
