"""Pin the device candidate bytes around cross-end LOOPBACK tests only."""

import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT.parent / "evidence"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    receipt_path = Path(sys.argv[1]).resolve()
    original = receipt_path.read_bytes()
    receipt = json.loads(original)
    source = Path(receipt["worktree"])

    def check():
        head = subprocess.check_output(
            ["git", "-C", str(source), "rev-parse", "HEAD"], text=True
        ).strip()
        status = subprocess.check_output(
            ["git", "--no-optional-locks", "-C", str(source), "status", "--porcelain"],
            text=True,
        )
        assert head == receipt["head"] and not status, "device candidate is not frozen"
        files = {entry["path"]: entry["sha256"] for entry in receipt["source_files"]}
        actual = {path: sha(source / path) for path in files}
        assert actual == files, "device source differs from frozen receipt"
        for path, expected in receipt["c2_contract_sha256"].items():
            assert sha(source / "eval_api/contract/cert" / path) == expected
            assert sha(ROOT.parent / "contract" / path) == expected
            assert (
                sha(ROOT / "backend/app/services/certificates/contract" / path)
                == expected
            )
        assert receipt_path.read_bytes() == original, "freeze receipt changed"
        return dict(
            head=head,
            source_sha256=actual,
            c2_contract_sha256=receipt["c2_contract_sha256"],
            worktree_clean=True,
        )

    before = check()
    label = os.environ.get("CERT_OFFLINE_REPORT", "cross-end-final")
    assert re.fullmatch(r"[a-z0-9-]{1,80}", label)
    env = dict(os.environ, CERT_DEVICE_SOURCE=str(source), CERT_OFFLINE_REPORT=label)
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools/run_certificate_offline_tests.py"),
            "backend/tests/test_certificate_cross_end.py",
        ],
        cwd=ROOT,
        env=env,
    )
    after = check()
    assert before == after
    evidence = dict(
        fixture_only=True,
        device_connected=False,
        production_8112_accessed=False,
        actual_signing=False,
        evaluation_calls=0 if result.returncode == 0 else None,
        receipt_sha256=hashlib.sha256(original).hexdigest(),
        before=before,
        after=after,
        exit_code=result.returncode,
        completed_at=datetime.now(timezone.utc).isoformat(),
    )
    (EVIDENCE / (label + "-device-receipt.json")).write_bytes(original)
    (EVIDENCE / (label + "-source-verification.json")).write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), "utf-8"
    )
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
