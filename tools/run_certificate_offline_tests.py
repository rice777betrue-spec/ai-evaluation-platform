"""Run selected regressions in isolated DBs, block physical-device/network I/O."""

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT.parent / "evidence"
EVIDENCE.mkdir(exist_ok=True)
files = sys.argv[1:]
if not files:
    files = [
        "backend/tests/test_certificate_lifecycle.py",
        "backend/tests/test_certificate_migration.py",
        "backend/tests/test_certificate_io.py",
        "backend/tests/test_certificate_browser.py",
        "backend/tests/test_certificate_cross_end.py",
    ]
with TemporaryDirectory(prefix="cert-offline-") as temp:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AI_EVAL_")}
    env.update(
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        CERT_OFFLINE_LOOPBACK_ONLY="1",
        AI_EVAL_DB=str(Path(temp) / "uninitialized-safe.sqlite"),
        PYTHONPATH=os.pathsep.join(
            [
                str(ROOT / "tools/offline_cert_guard"),
                str(ROOT / "backend"),
                str(ROOT / ".offline-deps"),
            ]
        ),
    )
    if browser := os.environ.get("CERT_OFFLINE_BROWSER"):
        assert Path(browser).is_file()
        env["AI_EVAL_BROWSER"] = browser
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", *files, "-q", "--tb=short"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    label = (
        "certificate-tests"
        if all("test_certificate" in f for f in files)
        else "historical-regression"
    )
    if requested := os.environ.get("CERT_OFFLINE_REPORT"):
        assert re.fullmatch(r"[a-z0-9-]{1,80}", requested)
        label = requested
    # Keep stdout UTF-8 bytes exactly: Windows text mode would rewrite LF to CRLF
    # and make an in-memory digest differ from the published artifact.
    log_bytes = result.stdout.encode("utf-8")
    (EVIDENCE / (label + ".log")).write_bytes(log_bytes)
    (EVIDENCE / (label + ".json")).write_text(
        json.dumps(
            dict(
                fixture_only=True,
                device_connected=False,
                loopback_guard=True,
                tests=files,
                exit_code=result.returncode,
                elapsed_seconds=round(time.monotonic() - started, 3),
                completed_at=datetime.now(timezone.utc).isoformat(),
                log_sha256=hashlib.sha256(log_bytes).hexdigest(),
                log_digest_semantics="sha256 of published raw UTF-8 bytes",
            ),
            indent=2,
        ),
        encoding="utf-8",
    )
    print(result.stdout)
    raise SystemExit(result.returncode)
