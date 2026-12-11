"""Normal 8112 host: one DB worker, cooperative local shutdown, no device startup."""

import json
import os
import sys
import threading
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone
import uvicorn
from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "artifacts/runtime-8112"


def main():
    assert os.environ["AI_EVAL_DB"] == str(RUNTIME / "platform.sqlite")
    generation = uuid4().hex
    with FileLock(str(RUNTIME / "daily-host.lock"), timeout=0):
        server = uvicorn.Server(
            uvicorn.Config(
                "app.main:app", host="127.0.0.1", port=8112, workers=1, access_log=False
            )
        )
        stopped = threading.Event()

        def watch():
            while not stopped.wait(0.25):
                try:
                    request = json.loads(
                        (RUNTIME / "stop-request.json").read_text("utf-8")
                    )
                except (OSError, ValueError):
                    continue
                if request == {"generation": generation, "action": "graceful-stop"}:
                    server.should_exit = True
                    return

        info = dict(
            pid=os.getpid(),
            generation=generation,
            port=8112,
            db=str(RUNTIME / "platform.sqlite"),
            started_at=datetime.now(timezone.utc).isoformat(),
            build=os.environ.get("AI_EVAL_BUILD", "development"),
        )
        (RUNTIME / "daily-instance.json").write_text(
            json.dumps(info, indent=2), "utf-8"
        )
        thread = threading.Thread(target=watch, name="daily-shutdown", daemon=True)
        thread.start()
        try:
            server.run()
        finally:
            stopped.set()
            thread.join(2)
            (RUNTIME / ("stopped-" + generation + ".json")).write_text(
                json.dumps(
                    {**info, "stopped_at": datetime.now(timezone.utc).isoformat()}
                ),
                "utf-8",
            )


if __name__ == "__main__":
    main()
