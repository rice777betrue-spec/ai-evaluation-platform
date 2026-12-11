"""PRE-002B local handoff invariants. Fixed slot/DB; no device client or migrations."""

import http.client
import importlib.util
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from filelock import FileLock, Timeout

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
LAB = Path(os.environ["LOCALAPPDATA"]) / "AI-Eval-Lab/PRE-002B-20261209"
DB = LAB / "runtime/platform.sqlite"
LEDGER = DB.with_name(DB.name + ".xiyue-ledger.sqlite3")
OPS = LAB / "runtime/pb01"
OLD = LAB / "field-window-01"
LEGACY = LAB / "sealed_instance.py"
LEGACY_SHA = "db6184fdda06f1f5199b80145e0b05f8e46997cfbbf77197c519060aaabd85c6"
PROJECT = "9ca0b51cad8e4dee94fd7f2a8be322fa"
TARGET = "47317d01bea347f6a36d6f1f3e062889"
REVISION = "pre002b-b0-model-r1"
RULES = {
    "f811b53205624459a6f0b07b325fd0b8": ("exact", "8", None),
    "3581bda848a049678edce6bf6e227621": ("behavior", "xy.llm.generate", "completed"),
}
ARCHIVE_MANIFEST = "4e701bcbada303d382c1455cea83d393bc16ba88b37939be92acfa5ee606d59f"
ARCHIVE_PROFILE = "0641d0e96953212a024182dab094aadfa34eac4f004b7137f8dc3c0199608f68"
MODES = ("sealed", "field-offline", "history-review")
PORT = 8126
BASE = "/api/v1/projects/" + PROJECT


class Refuse(RuntimeError):
    """Operator-facing message. Never include request headers or key material."""


def need(condition, message):
    if not condition:
        raise Refuse(message)


def now():
    return datetime.now(UTC).astimezone().isoformat(timespec="milliseconds")


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def publish(path, obj, *, replace=False):
    """Atomic UTF-8 receipt; on Windows rename refuses to overwrite by default."""
    tmp = path.with_suffix("." + uuid4().hex + ".tmp")
    with tmp.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    try:
        (os.replace if replace else os.rename)(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def lock_at(path):
    return FileLock(
        str(path), timeout=0, preserve_lock_file=True, fallback_to_soft=False
    )


def db_lock_free():
    try:
        with lock_at(str(DB) + ".server.lock"):
            return True
    except Timeout:
        return False


def shape():
    need(not sys.flags.optimize, "Optimized Python is not allowed in this runbook")
    need(
        Path(sys.executable).resolve() == (REPO / ".venv/Scripts/python.exe").resolve(),
        "Wrong interpreter",
    )
    for p in (
        LAB,
        DB,
        LEDGER,
        OLD,
        LEGACY,
        LAB / "registry/bindings.json",
        LAB / "secrets/project-access.json",
    ):
        need(
            p.exists() and p.resolve(strict=True) == p, "Missing or redirected lab path"
        )
    need(read(LAB / "registry/bindings.json") == [], "Sealed registry changed")
    need(
        (OLD / "STOP").is_file()
        and (OLD / "phase").read_text("ascii").strip() == "hold",
        "Archived window must remain closed",
    )
    need(sha(LEGACY) == LEGACY_SHA, "Unrecognized legacy startup file")
    need((LAB / "dist/index.html").is_file(), "Missing prepared frontend")


def install_seal():
    shape()
    spec = importlib.util.spec_from_file_location("pb01_sealed_baseline", LEGACY)
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)
    legacy.bind_prepare_env(REPO, LAB)  # same no-DNS/no-nonloopback policy as legacy


def database_state():
    result = {}
    for label, path in (("main", DB), ("ledger", LEDGER)):
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
        ) as c:
            c.execute("PRAGMA query_only=ON")
            c.execute("BEGIN")
            need(
                c.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                and not c.execute("PRAGMA foreign_key_check").fetchall(),
                label + " integrity or FK failure",
            )
            tables = [
                name
                for (name,) in c.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            counts = {
                name: c.execute(
                    'SELECT count(*) FROM "' + name.replace('"', '""') + '"'
                ).fetchone()[0]
                for name in tables
            }
            st = path.stat()
            need(st.st_ino != 0, "File identity not available")
            data = {
                "name": path.name,
                "file_id": [str(st.st_dev), str(st.st_ino)],
                "sha256": sha(path),
                "counts": counts,
                "integrity": "ok",
                "fk_violations": 0,
                "journal_mode": c.execute("pragma journal_mode").fetchone()[0],
            }
            if label == "main":
                project = c.execute(
                    "SELECT id,archived,judge_settings FROM projects"
                ).fetchall()
                need(
                    len(project) == 1
                    and project[0][:2] == (PROJECT, 0)
                    and not json.loads(project[0][2] or "{}"),
                    "Expected one active dedicated project and no judge settings",
                )
                rows = c.execute(
                    "SELECT id,rule FROM metric_versions WHERE project_id=?", (PROJECT,)
                ).fetchall()
                rules = {
                    i: tuple(json.loads(v).get(k) for k in ("kind", "value", "state"))
                    for i, v in rows
                }
                need(rules == RULES, "Published local rules differ")
                data.update(
                    project=PROJECT,
                    rules=rules,
                    schema=c.execute(
                        "SELECT version_num FROM alembic_version"
                    ).fetchone()[0],
                    unsettled=c.execute(
                        "SELECT count(*) FROM runs WHERE lifecycle NOT IN ('completed','failed','stopped','interrupted') OR execution='running'"
                    ).fetchone()[0],
                    pending_scores=c.execute(
                        "SELECT count(*) FROM metric_results WHERE status='judging'"
                    ).fetchone()[0],
                )
            else:
                data.update(
                    outstanding={
                        k: c.execute(q).fetchone()[0]
                        for k, q in {
                            "holds": "SELECT count(*) FROM holds",
                            "sessions": "SELECT count(*) FROM sessions WHERE active<>0",
                            "controls": "SELECT count(*) FROM controls WHERE state NOT IN ('done','denied')",
                            "requests": "SELECT count(*) FROM requests WHERE state NOT IN ('done','denied')",
                        }.items()
                    }
                )
            result[label] = data
    return result


def quiet(state):
    need(
        not state["main"]["unsettled"]
        and not state["main"]["pending_scores"]
        and not any(state["ledger"]["outstanding"].values()),
        "Unfinished task, session, score or reconciliation; do not switch",
    )


def frozen_baseline(state):
    """Acceptance for THIS offline round only; never clear rows to make it pass."""
    quiet(state)
    for k, expected in [
        (
            "main",
            {"projects": 1, "metrics": 2, "metric_versions": 2, "alembic_version": 1},
        ),
        ("ledger", {"identities": 1, "manifests": 1, "verified": 1}),
    ]:
        counts = state[k]["counts"]
        need(
            set(expected) <= counts.keys()
            and all(v == expected.get(t, 0) for t, v in counts.items()),
            k + " differs from PRE-002B baseline",
        )


def evidence_anchor(state):
    return {
        k: {f: state[k][f] for f in ("file_id", "counts", "sha256")}
        for k in ("main", "ledger")
    }


def credential():
    data = read(LAB / "secrets/project-access.json")
    need(
        data["project_id"] == PROJECT
        and data["origin"] == "http://127.0.0.1:8126"
        and data["token"],
        "Wrong local project credential",
    )
    return data["token"]


def local_http(path, *, auth=False, denied_post=False):
    # Fixed numeric loopback peer, no proxy, redirect handling, or remote URL argument.
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=4)
    headers = {"Authorization": "Bearer " + credential()} if auth else {}
    if denied_post:
        headers["Content-Type"] = "application/json"
    try:
        c.request(
            "POST" if denied_post else "GET",
            path,
            b"{}" if denied_post else None,
            headers,
        )
        r = c.getresponse()
        buf = r.read()
        return r.status, buf
    finally:
        c.close()


def local_checks(mode, *, probe_writes=False):
    """Call only after the controller has matched the owner. No POST to legacy."""
    from pb01_review import DIST, MODE
    dist = DIST if mode == MODE else LAB / "dist"
    need(
        local_http("/api/v1/health")[0] == 200
        and local_http("/") == (200, (dist / "index.html").read_bytes()),
        "Wrong health or frontend",
    )
    unauth, _ = local_http(BASE)
    need(unauth == 401, "Anonymous project request was not rejected")

    def get(path):
        status, buf = local_http(BASE + path, auth=True)
        need(status == 200, "Authenticated local read failed: " + path)
        return json.loads(buf)["data"]

    targets = get("/targets")
    need(
        all(t["id"] == TARGET and t["adapter"] == "xiyue.model" for t in targets),
        "Unexpected target",
    )
    need(
        get("")["id"] == PROJECT
        and not get("/judge-settings")
        and not get("/model-catalog"),
        "Wrong project or judge state",
    )
    binding = get("/xiyue-bindings")
    need([b["id"] for b in binding] == [], "Unexpected candidate list")
    metrics = get("/metrics")
    versions = {
        v["id"] for m in metrics for v in get("/metrics/" + m["id"] + "/versions")
    }
    need(versions == set(RULES), "Unexpected API rule versions")
    blocked = {}
    if mode != "legacy" and probe_writes:
        for suffix in ("/targets", "/tasks"):
            status, buf = local_http(BASE + suffix, auth=True, denied_post=True)
            need(
                status == 423 and json.loads(buf)["error"]["code"] == "pb01_read_only",
                "Write gate not proven",
            )
            blocked[suffix] = status
    return {
        "origin": "127.0.0.1:8126",
        "health": 200,
        "frontend_sha256": sha(dist / "index.html"),
        "anonymous_project": unauth,
        "authorized_project": 200,
        "project": PROJECT,
        "rule_version_ids": sorted(RULES),
        "registered_targets": len(targets),
        "external_judges": 0,
        "local_catalogue": binding,
        "negative_write_probes": blocked,
    }
