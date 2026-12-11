"""Reconcile PB-01 operator receipts. Read-only to both SQLite files and the older window."""

import json
import xml.etree.ElementTree as ET
from ast import Add, BinOp, Call, Constant, FunctionDef, Name, parse, walk
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from pb01_lab import (
    LAB,
    OLD,
    OPS,
    REPO,
    credential,
    evidence_anchor,
    frozen_baseline,
    need,
    now,
    publish,
    read,
    sha,
)


def count(path):
    s = ET.parse(path).getroot().find("testsuite")
    need(
        all(int(s.attrib[x]) == 0 for x in ("errors", "failures", "skipped")),
        "Incomplete regression suite",
    )
    return int(s.attrib["tests"])


def reconcile(folder):
    ev = folder / "证据"
    work = folder.parent
    initial = read(ev / "01-切换前实测.json")
    final = read(ev / "20-最终只读检查.json")
    anchor = evidence_anchor(initial["databases"])
    frozen_baseline(initial["databases"])
    frozen_baseline(final["databases"])
    need(
        evidence_anchor(final["databases"]) == anchor,
        "DB identity, bytes or rows changed",
    )
    interval = [datetime.fromisoformat(v["sampled"]) for v in (initial, final)]
    events = [
        r
        for line in (OPS / "handoffs.jsonl").read_text("utf8").splitlines()
        if interval[0]
        <= datetime.fromisoformat((r := json.loads(line))["sampled"])
        <= interval[1]
    ]
    owner = initial["owner"]
    pending = None
    stopping = False
    gaps = []
    states = []
    noop = 0
    for r in events:
        evt = r["event"]
        if evt == "stop_requested":
            need(
                owner == r["owner"] and not stopping and pending is None,
                "Unexpected stop",
            )
            stopping = True
        elif evt == "released":
            need(
                owner
                and stopping
                and r["from_owner"] == owner
                and r["anchor"] == anchor,
                "Wrong release",
            )
            vacant = r["proof"]["vacant"]
            need(
                not vacant["listeners"]
                and not vacant["lab_processes"]
                and vacant["original_db_lock_acquired_and_released"]
                and vacant["host_lock_acquired_and_released"],
                "Release is not proven",
            )
            exit = r["proof"]["exit"]
            if owner["mode"] == "legacy":
                need(
                    exit["normal_event"]["normal_console_event"] == 1
                    and not exit["normal_event"]["forced_end"]
                    and len(exit["new_uvicorn_log_markers"]) == 3,
                    "Legacy shutdown not proven",
                )
            else:
                need(
                    exit["normal_lifespan_exit"]
                    and exit["stop_marker_matched"]
                    and not exit["scheduler_threads_after"],
                    "Dirty managed stop",
                )
            gaps.append(
                {
                    "released_at": r["sampled"],
                    "from_pid": owner["listener_pid"],
                    "proof": vacant,
                }
            )
            owner = None
            stopping = False
        elif evt == "starting":
            need(
                owner is None and pending is None and gaps and r["anchor"] == anchor,
                "Overlapping launch",
            )
            pending = r
        elif evt == "ready":
            c = r["checks"]
            o = c["owner"]
            live = c["live"]
            http = c["http"]
            need(
                pending
                and o["generation"] == pending["generation"]
                and r["anchor"] == anchor
                and r["mode"] == pending["mode"],
                "Startup mismatch",
            )
            need(
                c["db_lock_held"]
                and not c["boot"]["scheduler_threads_before"]
                and len(c["ready"]["scheduler_threads"]) == 1
                and len(live["scheduler_threads"]) == 1
                and c["ready"]["pid"] == live["pid"] == o["listener_pid"],
                "Wrong scheduler evidence",
            )
            need(
                http["health"] == 200
                and http["anonymous_project"] == 401
                and http["authorized_project"] == 200
                and http["registered_targets"] == 0
                and not http["external_judges"]
                and http["local_catalogue"] == []
                and http["negative_write_probes"] == {"/targets": 423, "/tasks": 423},
                "Activation, auth or write gate mismatch",
            )
            if r["mode"] == "field-offline":
                need(
                    c["ready"]["candidate"]["adapter"] == "xiyue.model"
                    and c["ready"]["candidate"]["dispatch_enabled"] is False,
                    "Missing internal candidate check",
                )
            else:
                need(
                    c["ready"]["candidate"] is None,
                    "Sealed service retained a candidate",
                )
            states.append(
                {
                    "at": r["sampled"],
                    "mode": r["mode"],
                    "generation": o["generation"],
                    "listener_pid": o["listener_pid"],
                    "worker_native_tid": live["scheduler_threads"][0],
                }
            )
            owner = o
            pending = None
        elif evt == "unchanged":
            need(
                r["checks"]["owner"] == owner and not stopping and pending is None,
                "Unexpected idempotent result",
            )
            noop += 1
        else:
            raise RuntimeError("Unexpected transition event")
    need(
        owner
        and owner == final["owner_check"]["owner"]
        and owner["mode"] == "sealed"
        and pending is None
        and not stopping,
        "Final sealed owner not proven",
    )
    need(
        noop
        and sum(s["mode"] == "field-offline" for s in states) >= 1
        and len(gaps) == len(states),
        "Planned sequence incomplete",
    )
    park = read(ev / "11-停机间隙独立核验.json")
    need(
        park["owner_check"]["listeners"] == []
        and park["owner_check"]["original_db_lock_acquired_and_released"]
        and evidence_anchor(park["databases"]) == anchor,
        "Missing independent parked proof",
    )
    need(
        initial["archived_stop_sha256"] == sha(OLD / "STOP")
        and (OLD / "phase").read_text("ascii").strip() == "hold",
        "Old window modified",
    )
    archive = work / "PRE-002B-真机窗口-20261209/证据/HTTP原件"
    old_logs = {}
    for name in ("wire-timing.jsonl", "tls.jsonl"):
        old_logs[name] = sha(OLD / name)
        need(old_logs[name] == sha(archive / name), "Original wire evidence changed")
    need(
        not (LAB / "approved-windows").exists(),
        "Unexpected live window staging; inspect separately",
    )
    core = {}
    with ZipFile(work / "DEV-004B-交付/源码.zip") as z:
        items = [
            p
            for p in (REPO / "backend/app/adapters/xiyue").iterdir()
            if p.is_file() and p.suffix in (".py", ".json")
        ] + [REPO / "backend/app/main.py", REPO / "backend/app/workers/serial.py"]
        for path in items:
            name = path.relative_to(REPO).as_posix()
            matches = [n for n in z.namelist() if n == name or n.endswith("/" + name)]
            need(
                len(matches) == 1
                and sha256(z.read(matches[0])).hexdigest() == sha(path),
                "Published engine or wire source differs: " + name,
            )
            core[name] = sha(path)
    src = REPO / "backend/app/adapters/xiyue/adapter.py"
    method = next(
        n
        for n in walk(parse(src.read_text("utf8")))
        if isinstance(n, FunctionDef) and n.name == "_control"
    )
    budgets = [
        x.value
        for n in walk(method)
        if isinstance(n, Call)
        for kw in n.keywords
        if kw.arg == "deadline"
        and isinstance((v := kw.value), BinOp)
        and isinstance(v.op, Add)
        and isinstance(v.left, Call)
        and isinstance(v.left.func, Name)
        and v.left.func.id == "monotonic"
        and isinstance((x := v.right), Constant)
    ]
    need(budgets == [4], "Unexpected session budget")
    tests = {
        "handoff_and_fresh_window_guards": count(ev / "17-交付版运维测试.xml"),
        "frozen_wire_fixtures": count(ev / "07-冻结协议离线回归.xml"),
    }
    raw = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in events).encode(
        "utf8"
    )
    need(credential().encode() not in raw, "Sensitive content in operator log")
    rawpath = ev / "21-本机交接逐条收据.jsonl"
    # Preserve the original private log lines byte-for-byte when the audit interval is the full log.
    original = (OPS / "handoffs.jsonl").read_bytes()
    need(
        [json.loads(l) for l in original.splitlines()] == events,
        "Additional transitions exist; do not silently publish them",
    )
    need(credential().encode() not in original, "Sensitive raw log")
    if rawpath.exists():
        need(rawpath.read_bytes() == original, "Conflicting sealed raw log")
    else:
        with rawpath.open("xb") as f:
            f.write(original)
    return {
        "as_of": now(),
        "decision": "PB01_LOCAL_PASS__DEVICE_NOT_RUN",
        "start": initial["sampled"],
        "end": final["sampled"],
        "legacy": initial["owner"],
        "managed_starts": states,
        "vacant_barriers": gaps,
        "duplicate_noop_count": noop,
        "final": owner,
        "final_health": final["owner_check"]["http"],
        "files_unchanged": anchor,
        "old_stop_sha256": sha(OLD / "STOP"),
        "old_phase": "hold",
        "sealed_wire_hashes": old_logs,
        "archived_core_byte_identical": core,
        "management_budget_seconds": budgets[0],
        "original_log_sha256": sha(rawpath),
        "tests": tests,
        "real_device_session_request_score_trace": "NOT_RUN",
        "new_lease": "ABSENT",
        "new_runner_executed": False,
    }


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("delivery", type=Path)
    args = ap.parse_args()
    folder = args.delivery.resolve(strict=True)
    r = reconcile(folder)
    dst = folder / "证据/22-独立验收汇总.json"
    if not dst.exists():
        publish(dst, r)
    else:
        need(
            {k: v for k, v in read(dst).items() if k != "as_of"}
            == {k: v for k, v in r.items() if k != "as_of"},
            "Archived report mismatch",
        )
    print(r["decision"], r["tests"], r["final"]["listener_pid"])
