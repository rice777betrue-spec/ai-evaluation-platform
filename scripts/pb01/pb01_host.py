"""Local, cooperative PRE-002B service host. No online mode and no management HTTP API."""

import os
import re
import socket
import sys
import threading
from contextlib import closing

from pb01_lab import (
    BASE,
    DB,
    LEDGER,
    MODES,
    OPS,
    PORT,
    database_state,
    install_seal,
    lock_at,
    need,
    now,
    publish,
    quiet,
    read,
)


from pb01_review import DIST, MODE, READ_PATHS, review_grant


def safe_read(path):
    if not path.startswith("/api"):
        return True  # local static mount
    if path in ("/api/v1/health", "/api/v1/projects", BASE):
        return True
    if path in {
        BASE + s
        for s in (
            "/profile",
            "/targets",
            "/tasks",
            "/overview",
            "/metrics",
            "/metric-library",
            "/xiyue-bindings",
            "/judge-settings",
            "/model-catalog",
            "/datasets",
            "/prompts",
            "/prompt-versions",
            "/experiments",
            "/reports",
            "/failures",
            "/runs",
        )
    }:
        return True
    return (
        re.fullmatch(re.escape(BASE) + r"/metrics/[0-9a-f]{32}/versions", path)
        is not None
    )


class InspectionOnly:
    def __init__(self, app, *, history=None):
        self.app = app
        self.history = history

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        review_read = (self.history is not None and scope['type'] == 'http'
                       and scope['method'] == 'GET' and scope['path'] in READ_PATHS)
        if review_read:
            scope = {**scope, 'state': {**scope.get('state', {}), 'history_review': self.history}}
        if scope["type"] == "http" and not review_read and (
            scope["method"] not in ("GET", "HEAD") or not safe_read(scope["path"])
        ):
            from starlette.responses import JSONResponse

            return await JSONResponse(
                {
                    "data": None,
                    "error": {
                        "code": "pb01_read_only",
                        "message": ("历史查阅模式：此操作不开放。查看已完成的评测请到「评测报告」；运行真机需另行申请窗口。"
                                    if self.history is not None else "本机准备实例已锁定写入和设备操作。"),
                    },
                },
                423,
                headers={"Cache-Control": "no-store"},
            )(scope, receive, send)
        await self.app(scope, receive, send)


def workers():
    return [
        t.native_id
        for t in threading.enumerate()
        if t.name == "serial-evaluation" and t.is_alive()
    ]


def should_stop(folder, gen):
    f = folder / "stop.json"
    return f.is_file() and read(f) == {"generation": gen, "action": "graceful-stop"}


def serve(mode, gen):
    need(
        mode in MODES and re.fullmatch("[a-f0-9]{32}", gen),
        "Invalid offline host generation",
    )
    install_seal()
    folder = OPS / gen
    pid = os.getpid()
    need(
        folder.resolve(strict=True) == folder
        and read(OPS / "intent.json") == {"generation": gen, "mode": mode},
        "No matching handoff intent",
    )
    need(
        not (folder / "stop.json").exists() and not (folder / "boot.json").exists(),
        "Do not restart a retired generation",
    )
    staged = None
    if mode == "field-offline":
        from pb01_candidate import check_candidate

        staged = (
            check_candidate()
        )  # binding unpublished again BEFORE app/scheduler start
    if mode == MODE:
        os.environ["AI_EVAL_FRONTEND_DIST"] = str(DIST)  # other generations retain the original bundle
    import uvicorn
    from app.adapters.xiyue.ledger import ledger_path
    from app.core.db import engine
    from app.main import app

    need(
        engine.url.database == str(DB) and ledger_path(DB) == LEDGER,
        "Application resolved different databases",
    )

    class Managed(uvicorn.Server):
        last_ping = None

        async def on_tick(self, counter):
            if counter == 0 and not (folder / "ready.json").exists():
                ids = workers()
                need(len(ids) == 1, "Expected exactly one evaluation worker")
                publish(
                    folder / "ready.json",
                    {
                        "sampled": now(),
                        "generation": gen,
                        "mode": mode,
                        "pid": pid,
                        "scheduler_threads": ids,
                        "files": [str(DB), str(LEDGER)],
                        "candidate": staged,
                        "registry": [],
                        "inspection_only": True,
                    },
                )
            if counter % 5 == 0:
                if should_stop(folder, gen):
                    self.should_exit = True
                ping = folder / "ping.json"
                if ping.is_file():
                    token = read(ping)
                    if token != self.last_ping:
                        publish(
                            folder / "pong.json",
                            {
                                "sampled": now(),
                                "generation": gen,
                                "nonce": token,
                                "pid": pid,
                                "scheduler_threads": workers(),
                            },
                            replace=True,
                        )
                        self.last_ping = token
            return await super().on_tick(counter)

    # Reserve this exact endpoint before Uvicorn enters the application's lifespan.
    with (
        lock_at(OPS / "host.lock"),
        closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock,
    ):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", PORT))
        state = database_state()
        quiet(state)
        need(
            {k: s["file_id"] for k, s in state.items()} == read(OPS / "identity.json"),
            "Original database identity changed",
        )
        need(not workers(), "Worker already present before lifespan")
        publish(
            folder / "boot.json",
            {
                "sampled": now(),
                "generation": gen,
                "pid": pid,
                "reserved_slot": PORT,
                "scheduler_threads_before": [],
            },
        )
        server = Managed(
            uvicorn.Config(
                InspectionOnly(app, history=review_grant() if mode == MODE else None),
                host="127.0.0.1",
                port=PORT,
                workers=1,
                lifespan="on",
                access_log=False,
                log_level="info",
            )
        )
        server.run(sockets=[sock])
        need(
            server.started and not workers(), "Unconfirmed application startup/shutdown"
        )
    publish(
        folder / "exit.json",
        {
            "sampled": now(),
            "generation": gen,
            "mode": mode,
            "pid": pid,
            "normal_lifespan_exit": True,
            "stop_marker_matched": should_stop(folder, gen),
            "scheduler_threads_after": workers(),
        },
    )


if __name__ == "__main__":
    need(len(sys.argv) == 4 and sys.argv[1] == "serve", "Use the PB-01 controller")
    serve(*sys.argv[2:])
