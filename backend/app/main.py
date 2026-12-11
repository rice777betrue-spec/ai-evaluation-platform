import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from filelock import FileLock
from sqlalchemy import text
from starlette.exceptions import HTTPException
from .api.routes import api
from .adapters.xiyue.bindings import BindingError
from .core.db import Session, engine
from .workers.serial import Worker, reconcile
from alembic.config import Config
from alembic.script import ScriptDirectory


@asynccontextmanager
async def lifespan(app):
    # Cross-process guard: never reconcile while another server owns this DB.
    with FileLock(engine.url.database + ".server.lock", timeout=0):
        try:
            with Session() as db:
                root = Path(__file__).resolve().parents[2]
                cfg = Config(); cfg.set_main_option("script_location", str(root / "backend/migrations"))
                if db.scalar(text("SELECT version_num FROM alembic_version")) != ScriptDirectory.from_config(cfg).get_current_head():
                    raise RuntimeError("Run alembic upgrade head before startup")
                reconcile(db)
            app.state.write_lock = asyncio.Lock()
            worker = Worker(); app.state.worker = worker; worker.thread.start()
            from app.services.certificates.runtime import start as start_cert_renewal
            renewal = None
            try:
                renewal = start_cert_renewal()
                yield
            finally:
                if renewal is not None:
                    renewal.stop.set(); renewal.thread.join()
                worker.stop.set(); worker.thread.join()
        finally:
            engine.dispose()


app = FastAPI(
    title="AI Eval Platform",
    version="0.9.5",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)
app.include_router(api)
from app.api.browser_session import router as browser_session_router
app.include_router(browser_session_router)
from app.api.connections import router as connections_router
app.include_router(connections_router)
from app.api.authoring import router as authoring_router
app.include_router(authoring_router)
from app.api.ux import router as ux_router
app.include_router(ux_router)
from app.api.experiments import router as experiments_router
from app.api.reporting import router as reports_router
from app.api.failures import router as failures_router
from app.api.generation import router as generation_router
for router in (experiments_router,reports_router,failures_router,generation_router):
    app.include_router(router)
app.mount(
    "/docs-assets",
    StaticFiles(directory=Path(__file__).parent / "api" / "swagger"),
    name="swagger-assets",
)


@app.get("/docs", include_in_schema=False)
async def swagger():
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title="AI Eval API",
        swagger_js_url="/docs-assets/swagger-ui-bundle.js",
        swagger_css_url="/docs-assets/swagger-ui.css",
        swagger_favicon_url="data:,",
        swagger_ui_parameters={"validatorUrl": None, "persistAuthorization": False},
    )


@app.middleware("http")
async def serial_writes(request, call_next):
    if not request.url.path.endswith(("/runs", "/scores", "/metric-trial", "/judge-settings/check", "/targets")) and request.method in ("PATCH", "POST", "PUT", "DELETE"):
        async with request.app.state.write_lock:
            return await call_next(request)
    return await call_next(request)


def failure(status, code, message, headers=None):
    return JSONResponse(
        status_code=status,
        content={"data": None, "error": {"code": code, "message": message}},
        headers=headers,
    )


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return failure(
        exc.status_code, "http_" + str(exc.status_code), exc.detail, exc.headers
    )


@app.exception_handler(BindingError)
async def binding_error(request, exc):
    return failure(409, 'product_binding', str(exc))


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    # Do not echo request bodies, credentials, or input values in validation errors.
    message = "; ".join(
        ".".join(map(str, e["loc"])) + ": " + e["type"] for e in exc.errors()[:6]
    )
    return failure(422, "invalid_request", message)


@app.exception_handler(Exception)
async def unexpected(request, exc):
    return failure(500, "internal_error", "Internal error; do not replay the request")


bundle = Path(os.environ.get("AI_EVAL_FRONTEND_DIST") or Path(__file__).resolve().parents[2] / "frontend/dist")
if bundle.is_dir():
    app.mount("/", StaticFiles(directory=bundle, html=True), name="workbench")



