"""Package source and public evidence only. Never migrate, install, or contact peers."""

import difflib
import hashlib
import json
import re
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DELIVERY = ROOT.parent
EVIDENCE = DELIVERY / "evidence"
OMIT = {
    "node_modules",
    "dist",
    ".venv",
    ".offline-deps",
    "artifacts",
    "__pycache__",
    ".git",
    ".pytest_cache",
    ".ruff_cache",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dump(path, data):
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())


def main():
    baseline = json.loads((EVIDENCE / "baseline-files.json").read_text("utf-8"))
    original = Path(baseline["source"])
    drift, modified = {}, {}
    for name, digest in baseline["files"].items():
        actual = sha((original / name).read_bytes())
        if actual != digest:
            drift[name] = dict(before=digest, after=actual)
        after = sha((ROOT / name).read_bytes())
        if after != digest:
            modified[name] = dict(before=digest, after=after)
    assert not drift, "original source drift; stop packaging and investigate"
    files = set(baseline["files"])
    for directory in ("backend/app/services/certificates", "tools"):
        files.update(
            p.relative_to(ROOT).as_posix()
            for p in (ROOT / directory).rglob("*")
            if p.is_file()
            and not any(part in OMIT for part in p.relative_to(ROOT).parts)
        )
    files.update(
        p.relative_to(ROOT).as_posix()
        for p in (ROOT / "backend/tests").glob("test_certificate_*.py")
    )
    files = sorted(files)
    added = {
        name: sha((ROOT / name).read_bytes())
        for name in files
        if name not in baseline["files"]
    }
    frozen = {
        name: sha((ROOT / name).read_bytes()) == digest
        for name, digest in baseline["files"].items()
        if "xiyue" in name and ("schema" in name or "examples" in name)
    }
    assert all(frozen.values())
    boundary = dict(
        original_source_files=len(baseline["files"]),
        original_source_drift=drift,
        modified_candidate=modified,
        added_candidate=added,
        frozen_eval_artifacts=frozen,
        original_git_head=subprocess.check_output(
            ["git", "-C", str(original), "rev-parse", "HEAD"], text=True
        ).strip(),
        basis="Full approved working-tree snapshot; not Git HEAD alone",
        checked_at=datetime.now(timezone.utc).isoformat(),
    )
    dump(EVIDENCE / "source-boundary-final.json", boundary)
    changes = DELIVERY / "changes"
    changes.mkdir(exist_ok=True)
    patches = []
    for name in sorted(modified):
        a = (original / name).read_text("utf-8").splitlines(keepends=True)
        b = (ROOT / name).read_text("utf-8").splitlines(keepends=True)
        patches.extend(
            difflib.unified_diff(a, b, fromfile="a/" + name, tofile="b/" + name)
        )
    (changes / "modified-existing-files.patch").write_bytes("".join(patches).encode())
    dump(
        changes / "source-changes.json",
        dict(
            modified=modified,
            added=added,
            added_files_location="Full originals under platform/; no live source has been changed",
        ),
    )
    source_hashes = {name: sha((ROOT / name).read_bytes()) for name in files}
    dump(changes / "candidate-source-sha256.json", source_hashes)

    # Earlier text-mode logs are retained. Explain the reported LF digest instead
    # of modifying the old artifact or calling it a raw-byte verification.
    integrity = {}
    for path in sorted(EVIDENCE.glob("*.json")):
        try:
            value = json.loads(path.read_text("utf-8"))
        except ValueError:
            continue
        if not isinstance(value, dict) or "log_sha256" not in value:
            continue
        log = path.with_suffix(".log")
        raw = log.read_bytes()
        raw_sha, lf_sha = sha(raw), sha(raw.replace(b"\r\n", b"\n"))
        declared = value["log_sha256"]
        assert declared in (raw_sha, lf_sha), "unexplained evidence log digest mismatch"
        integrity[log.name] = dict(
            reported=declared,
            raw_sha256=raw_sha,
            normalized_lf_sha256=lf_sha,
            raw_matches_reported=declared == raw_sha,
            note="raw exact"
            if declared == raw_sha
            else "Legacy runner hashed LF stdout before Windows text-mode CRLF write; original retained",
        )
    dump(EVIDENCE / "log-byte-integrity.json", integrity)

    archive_files = {"platform/" + name: ROOT / name for name in files}
    for directory in ("contract", "docs", "evidence", "changes"):
        for path in (DELIVERY / directory).rglob("*"):
            if path.is_file():
                archive_files[path.relative_to(DELIVERY).as_posix()] = path
    for path in DELIVERY.glob("*.md"):
        archive_files[path.name] = path
    actual_key = re.compile(
        rb"-----BEGIN (?:EC |RSA |ENCRYPTED )?PRIVATE KEY-----\s+[A-Za-z0-9+/=]{24,}"
    )
    for name, path in archive_files.items():
        assert not any(part in OMIT for part in Path(name).parts)
        assert not name.lower().endswith(
            (".pem", ".key", ".sqlite", ".sqlite3", ".db", ".zip")
        )
        assert not actual_key.search(path.read_bytes()), "private key material excluded"
    manifest = {
        name: sha(path.read_bytes()) for name, path in sorted(archive_files.items())
    }
    zip_path = DELIVERY.parent / "中台-证书自动续期-离线开发与联合验证-20261211.zip"
    assert not zip_path.exists(), "never overwrite an already delivered archive"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, path in sorted(archive_files.items()):
            archive.writestr(name, path.read_bytes())
        archive.writestr(
            "SHA256SUMS.json",
            json.dumps(manifest, ensure_ascii=False, indent=2).encode(),
        )
    with zipfile.ZipFile(zip_path) as archive:
        assert archive.testzip() is None
        for name, digest in manifest.items():
            assert sha(archive.read(name)) == digest
    result = dict(
        archive=str(zip_path),
        sha256=sha(zip_path.read_bytes()),
        entries=len(manifest) + 1,
        verified_content_files=len(manifest),
        source_files=len(files),
        modified=len(modified),
        added=len(added),
        secret_material_included=False,
        deployed=False,
    )
    dump(DELIVERY / "package-verification.json", result)
    zip_path.with_suffix(".zip.sha256").write_bytes(
        (result["sha256"] + "  " + zip_path.name + "\n").encode()
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
