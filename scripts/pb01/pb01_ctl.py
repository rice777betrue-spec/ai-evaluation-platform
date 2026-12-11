"""Operate the existing local 8126 slot. No board operations, alternate ports or DB flags."""

import argparse
import subprocess
import sys
import time
from uuid import uuid4

from filelock import Timeout
from pb01_lab import (
    HERE,
    LAB,
    MODES,
    OPS,
    Refuse,
    database_state,
    db_lock_free,
    evidence_anchor,
    frozen_baseline,
    local_checks,
    lock_at,
    need,
    now,
    publish,
    quiet,
    read,
    shape,
)
from pb01_owner import inventory, slot


def record(tag, **data):
    import json

    entry = {"sampled": now(), "event": tag, **data}
    with (OPS / "handoffs.jsonl").open("a", encoding="utf8", newline="\n") as f:
        f.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
    return entry


def ids(state):
    return {k: v["file_id"] for k, v in state.items()}


def private_setup():
    shape()
    OPS.mkdir(exist_ok=True)
    need(OPS.resolve(strict=True) == OPS, "Redirected operations directory")


def same_db(state):
    need(
        read(OPS / "identity.json") == ids(state),
        "Original DB or ledger identity changed; no start",
    )


def host_lock_free():
    try:
        with lock_at(OPS / "host.lock"):
            return True
    except Timeout:
        return False


def require_free(raw, database_free, host_free):
    need(
        not raw["listeners"] and not raw["processes"],
        "Port or lab service is still occupied; no launch",
    )
    need(
        database_free and host_free,
        "Database or host lifetime lock not released; no launch",
    )


def free_slot():
    raw = inventory()
    require_free(raw, db_lock_free(), host_lock_free())
    return {
        "sampled": now(),
        "listeners": raw["listeners"],
        "lab_processes": raw["processes"],
        "original_db_lock_acquired_and_released": True,
        "host_lock_acquired_and_released": True,
    }


def until(fn, message, seconds=25):
    end = time.monotonic() + seconds
    while True:
        value = fn()
        if value:
            return value
        if time.monotonic() >= end:
            raise Refuse(message)
        time.sleep(0.16)


def check_alive(owner, *, probe_writes=False):
    need(owner, "No local service")
    need(not db_lock_free(), "Expected database lock owner")
    r = {"owner": owner, "db_lock_held": True}
    if owner["mode"] != "legacy":
        gen = owner["generation"]
        folder = OPS / gen
        ready = read(folder / "ready.json")
        need(
            ready["mode"] == owner["mode"]
            and ready["generation"] == gen
            and ready["pid"] == owner["listener_pid"]
            and not host_lock_free(),
            "Startup receipt or lifetime lock mismatch",
        )
        need(not (folder / "stop.json").exists(), "Instance is already draining")
        nonce = uuid4().hex
        publish(folder / "ping.json", nonce, replace=True)

        def fresh():
            p = folder / "pong.json"
            if not p.is_file():
                return None
            obj = read(p)
            return obj if obj["nonce"] == nonce else None

        pong = until(fresh, "No current in-process scheduler receipt", 5)
        need(
            pong["generation"] == gen
            and pong["pid"] == ready["pid"]
            and len(pong["scheduler_threads"]) == 1,
            "Cannot confirm exactly one active scheduler",
        )
        r.update(boot=read(folder / "boot.json"), ready=ready, live=pong)
    r["http"] = local_checks(owner["mode"], probe_writes=probe_writes)
    need(slot() == owner, "Local owner changed during inspection")
    return r


def ask_stop(owner):
    if owner["mode"] == "legacy":
        # Normal Uvicorn console control, no generic PID control, kill or elevation.
        publish(
            OPS / "legacy-handoff.json",
            {
                "sampled": now(),
                "owner": owner,
                "log_offset": (LAB / "logs/service.err").stat().st_size,
            },
        )
        p = subprocess.run(
            [
                sys.executable,
                "-B",
                "-X",
                "utf8",
                str(HERE / "pb01_legacy.py"),
                "legacy-console-once",
            ],
            capture_output=True,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=30,
        )
        need(
            p.returncode == 0,
            "Legacy console handoff not confirmed; inspect the old owner, do not send another event",
        )
    else:
        gen = owner["generation"]
        publish(OPS / gen / "stop.json", {"generation": gen, "action": "graceful-stop"})


def confirm_stopped(owner):
    def empty():
        raw = inventory()
        return not raw["listeners"] and not raw["processes"]

    until(empty, "Old PID/port still present; frozen, no next process", 30)
    vacant = free_slot()
    if owner["mode"] == "legacy":
        offset = read(OPS / "legacy-handoff.json")["log_offset"]
        with (LAB / "logs/service.err").open("rb") as f:
            f.seek(offset)
            log = f.read()
        markers = [
            "Shutting down",
            "Application shutdown complete.",
            f"Finished server process [{owner['listener_pid']}]",
        ]
        need(
            all(m.encode() in log for m in markers),
            "No positive proof of graceful legacy shutdown; no start",
        )
        receipt = {
            "normal_event": read(OPS / "legacy-interrupt-sent.json"),
            "dedicated_console": read(OPS / "legacy-interrupt-intent.json"),
            "new_uvicorn_log_markers": markers,
        }
    else:
        receipt = read(OPS / owner["generation"] / "exit.json")
        need(
            receipt["pid"] == owner["listener_pid"]
            and receipt["generation"] == owner["generation"]
            and receipt["normal_lifespan_exit"]
            and receipt["stop_marker_matched"]
            and receipt["scheduler_threads_after"] == [],
            "Clean stop not proven",
        )
    return {"vacant": vacant, "exit": receipt}


def release(owner):
    before = database_state()
    quiet(before)
    same_db(before)
    need(slot() == owner and not db_lock_free(), "Source owner changed before release")
    record("stop_requested", mode=owner["mode"], owner=owner)
    ask_stop(owner)
    proof = confirm_stopped(owner)
    after = database_state()
    quiet(after)
    same_db(after)
    need(
        evidence_anchor(before) == evidence_anchor(after),
        "Data changed during handoff; hold for reconciliation",
    )
    ticket = record(
        "released", from_owner=owner, proof=proof, anchor=evidence_anchor(after)
    )
    publish(
        OPS / "position.json",
        {"state": "parked", "released_at": ticket["sampled"]},
        replace=True,
    )
    return ticket


def launch(mode):
    need(mode in MODES, "Only offline modes are supported")
    need(read(OPS / "position.json")["state"] == "parked", "No positive release ticket")
    vacant = free_slot()
    state = database_state()
    quiet(state)
    same_db(state)
    if mode == "field-offline":
        frozen_baseline(state)
    gen = uuid4().hex
    folder = OPS / gen
    folder.mkdir()
    intent = {"generation": gen, "mode": mode}
    publish(OPS / "intent.json", intent, replace=True)
    publish(folder / "start-anchor.json", evidence_anchor(state))
    record("starting", **intent, vacant=vacant, anchor=evidence_anchor(state))
    publish(OPS / "position.json", dict(state="starting", **intent), replace=True)
    with (folder / "service.log").open("xb") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-X",
                "utf8",
                str(HERE / "pb01_host.py"),
                "serve",
                mode,
                gen,
            ],
            cwd=HERE,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            close_fds=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def startup():
        need(
            proc.poll() is None,
            "Offline launcher exited before readiness; do not start another instance",
        )
        return (folder / "ready.json").is_file()

    until(startup, "Readiness timeout; no automatic retry, inspect this generation", 35)
    owner = slot()
    need(
        owner
        and (owner["generation"], owner["mode"]) == (gen, mode)
        and proc.pid in [p["pid"] for p in owner["members"]],
        "Listener does not belong to new generation",
    )
    checks = check_alive(owner, probe_writes=True)
    after = database_state()
    quiet(after)
    same_db(after)
    need(
        evidence_anchor(state) == evidence_anchor(after),
        "Data changed across service startup",
    )
    publish(OPS / "position.json", dict(state="running", **intent), replace=True)
    return record("ready", mode=mode, checks=checks, anchor=evidence_anchor(after))


def operate(action):
    private_setup()
    with lock_at(OPS / "switch.lock"):
        owner = slot()
        state = database_state()
        quiet(state)
        identity = OPS / "identity.json"
        if identity.exists():
            same_db(state)
        if action == "status":
            return {
                "sampled": now(),
                "owner_check": check_alive(owner) if owner else free_slot(),
                "databases": state,
            }
        if action == "adopt":
            need(
                owner and owner["mode"] == "legacy",
                "adopt is only for the known legacy owner",
            )
            frozen_baseline(state)
            check_alive(owner)
            if not identity.exists():
                publish(identity, ids(state))
            release(owner)
            return launch("sealed")
        need(identity.is_file(), "Legacy slot has not been adopted")
        if action == "recover-parked":
            pos = read(OPS / "position.json")
            intent = read(OPS / "intent.json")
            need(pos == dict(state="starting", **intent), "No unfinished managed start")
            need(not owner, "An instance still exists; never start another one")
            vacant = free_slot()
            folder = OPS / intent["generation"]
            need(
                not (folder / "boot.json").exists(),
                "A lifespan may have started; manual review required",
            )
            need(
                read(folder / "start-anchor.json") == evidence_anchor(state),
                "Data changed since failed start",
            )
            if not (folder / "stop.json").exists():
                publish(
                    folder / "stop.json",
                    {"generation": intent["generation"], "action": "graceful-stop"},
                )
            vacant = free_slot()
            ticket = record(
                "recovered_parked_preboot",
                vacant=vacant,
                generation=intent["generation"],
            )
            publish(
                OPS / "position.json",
                {"state": "parked", "released_at": ticket["sampled"]},
                replace=True,
            )
            return ticket
        if action == "restore":
            need(not owner, "restore requires an empty and explicitly parked slot")
            return launch("sealed")
        need(owner and owner["mode"] in MODES, "Not a known managed owner")
        checks = check_alive(owner)
        if action == owner["mode"]:
            return record("unchanged", checks=checks)
        need(action == "park" or action in MODES, "Unknown operation")
        if action == "history-review":
            from pb01_review import review_grant
            review_grant()  # Refuse without stopping the existing service if scope is invalid.
        stop = release(owner)
        return stop if action == "park" else launch(action)


if __name__ == "__main__":
    import json

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "action",
        choices=["status", "adopt", *MODES, "park", "restore", "recover-parked"],
    )
    args = ap.parse_args()
    try:
        r = operate(args.action)
        print(json.dumps(r, ensure_ascii=False, indent=2))
    except Timeout:
        print("NO_GO: lock already held; no competing transition", file=sys.stderr)
        sys.exit(3)
    except (Refuse, OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        print(
            "NO_GO:",
            str(e) if isinstance(e, Refuse) else type(e).__name__,
            file=sys.stderr,
        )
        sys.exit(3)
