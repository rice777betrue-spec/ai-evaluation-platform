"""Prepare a NEW local window folder from reviewed tools. Never starts or contacts a service.

check-sources compiles in memory only. stage-files requires external, fresh, matching
operator/peer documents and a positively parked slot. It does not grant authorization.
"""

import json
import re
import socket
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pb01_lab import (
    LAB,
    OLD,
    OPS,
    PROJECT,
    TARGET,
    database_state,
    lock_at,
    need,
    now,
    publish,
    quiet,
    read,
    sha,
    shape,
)

WORK = Path(r"E:\codex评测中台开发")
PRE = WORK / "PRE-002B-中台联调"
SRC = WORK / "PRE-002B-真机窗口-20261209/工具"
OLD_ID = "PRE002B-20261209-173250-model-01"
FINGERPRINTS = {
    "field_runtime.py": "2ca9943b3ee4bf49fa29b4f86d9b1dd95c4ddba560c5109fd32994587bcf8a85",
    "local_client.py": "421ca7aff7da286cf50374e5a958e4ecb04411bdd724397c9bc6d78ceaf2f98c",
    "window_guard.py": "201aabd676329178164c952b69e76601f77545b349f38935f0062eb764a97714",
}


def new_id(value):
    need(
        isinstance(value, str)
        and re.fullmatch(r"PRE002B-\d{8}-\d{6}-model-\d{2}", value)
        and value != OLD_ID,
        "Closed or invalid window ID",
    )
    return value


def bind_approval(files, at):
    # These are operator-side receipts, not new device wire fields. Record actual human consent out of band.
    lease = read(files / "lease-approved.json")
    wid = new_id(lease["window_id"])
    a = read(files / "operator-approval.json")
    start, end = (datetime.fromisoformat(lease[k]) for k in ("not_before", "not_after"))
    need(
        start.tzinfo
        and end.tzinfo
        and start <= at < end
        and 0 < (end - start).total_seconds() <= 1800,
        "No current, <=30-minute lease",
    )
    need(
        lease["schema"] == "pre002b-window/1"
        and lease["mode"] == "model"
        and lease["approved"] is True
        and lease["stop_voice_confirmed"] is True
        and lease["max_inference_requests"] == 1
        and lease["business_allowed"] is False
        and bool(lease["approval_reference"]),
        "Peer grant is not for the one approved model request",
    )
    need(
        a["window_id"] == wid
        and a["project_id"] == PROJECT
        and a["target_id"] == TARGET
        and a["human_approval_reference"].strip()
        and a["external_judge"] is False
        and a["batch"] is False,
        "Missing matching new operator sign-off",
    )
    need(
        lease["machine_id_sha256"]
        == "fa90a6f3031009c62f436b80425e4d893da2b16b6e4cf818577cc8be24f7bda5"
        and lease["binding_sha256"]
        == "55baad3de1de622b5f0022e356327e290614e36b09d79c8cb41b28e77becd298",
        "Peer slot or binding identity changed; separate review required",
    )
    for field, name in [
        ("lease_sha256", "lease-approved.json"),
        ("ready_sha256", "device-ready-original.json"),
        ("manifest_sha256", "manifest.raw.json"),
        ("profile_sha256", "profile.json"),
    ]:
        need(
            a[field] == sha(files / name),
            "New handoff bytes differ from operator sign-off",
        )
    manifest = read(files / "manifest.raw.json")
    need(
        manifest["load_verified"] is True
        and manifest["mode"] == "model"
        and manifest["business_commit"] == lease["deployment_commit"]
        and manifest["profile_sha256"] == a["profile_sha256"],
        "New manifest/profile/lease mismatch",
    )
    need(
        a["ready_sha256"] != sha(OLD / "device-ready-original.json"),
        "Old READY cannot authorize another window",
    )
    ready = read(files / "device-ready-original.json")
    observed = datetime.fromisoformat(ready["at"])
    need(
        observed.tzinfo
        and start <= observed <= at
        and all(
            ready["counts"].get(k) == 0 for k in ("sessions", "controls", "requests")
        ),
        "READY not fresh or prior activity present",
    )
    return wid, lease, a


def validated_runtime_state(state):
    shape()
    need(
        state.parent == LAB / "approved-windows"
        and state.resolve(strict=True) == state,
        "Unrecognized private window path",
    )
    wid, lease, a = bind_approval(state / "handoff", datetime.now(UTC))
    need(wid == state.name, "Window and private folder differ")
    need(
        not (state / "local-handoff-return.json").exists(),
        "Window was already returned; no reopening",
    )
    pos = read(OPS / "position.json")
    need(
        pos.get("state") == "parked"
        or (pos.get("state") == "field-owned" and pos.get("window_id") == wid),
        "Managed slot has not been handed off to this window",
    )
    return lease, a


def check_permit(state, permit):
    lease, a = validated_runtime_state(state)
    need(
        (
            permit["start"],
            permit["end"],
            permit["owner_turn"],
            permit["manifest_raw_sha256"],
            permit["profile_raw_sha256"],
            permit["device_ready_raw_sha256"],
        )
        == (
            lease["not_before"],
            lease["not_after"],
            a["human_approval_reference"],
            a["manifest_sha256"],
            a["profile_sha256"],
            a["ready_sha256"],
        ),
        "Permit does not match fresh sign-off",
    )


@contextmanager
def field_socket(server, state_dir):
    # Only used by the separately approved runner. No egress operations here.
    from pb01_ctl import same_db
    from pb01_lab import PORT, db_lock_free

    with lock_at(OPS / "switch.lock"), lock_at(OPS / "host.lock"):
        need(
            read(OPS / "position.json")["state"] == "parked" and db_lock_free(),
            "Release the managed owner first",
        )
        need(
            not (state_dir / "STOP").exists()
            and not (state_dir / "stop-local-server").exists()
            and (state_dir / "phase").read_text("ascii").strip() == "readonly"
            and (state_dir / "verified.json").is_file(),
            "Need successful new-window read-only verification before starting field service",
        )
        s = database_state()
        same_db(s)
        quiet(s)
        with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", PORT))
            publish(
                state_dir / "local-field-start.json",
                {"sampled": now(), "window_id": state_dir.name},
            )
            publish(
                OPS / "position.json",
                {"state": "field-owned", "window_id": state_dir.name},
                replace=True,
            )
            yield sock
        # Never publish a return receipt on exceptions, ambiguous controls or open sessions.
        from threading import enumerate as live_threads

        need(
            server.started
            and (state_dir / "stop-local-server").is_file()
            and not any(t.name == "serial-evaluation" for t in live_threads())
            and db_lock_free(),
            "Field shutdown not confirmed; do not restore a scheduler",
        )
        final = database_state()
        same_db(final)
        quiet(final)
        receipt = {
            "sampled": now(),
            "window_id": state_dir.name,
            "graceful_exit": True,
            "scheduler_threads_after": [],
            "original_db_lock_released": True,
        }
        publish(state_dir / "local-handoff-return.json", receipt)
        publish(
            OPS / "position.json",
            {"state": "parked", "released_at": receipt["sampled"]},
            replace=True,
        )


def rendered():
    refs = {
        name: (PRE / "复核" if name == "window_guard.py" else SRC) / name
        for name in FINGERPRINTS
    }
    need(
        all(sha(p) == FINGERPRINTS[k] for k, p in refs.items()),
        "Reviewed runner or window guards changed",
    )
    code = refs["field_runtime.py"].read_text("utf8")

    def replace(old, new):
        nonlocal code
        need(code.count(old) == 1, "Unexpected reviewed code layout")
        code = code.replace(old, new)

    replace(
        "PRE=Path(__file__).resolve().parents[2]/'PRE-002B-中台联调'",
        "PRE=Path(" + repr(str(PRE)) + ")",
    )
    replace(
        "STATE=LAB/'field-window-01'",
        "STATE=Path(__file__).resolve().parent\nsys.path.insert(0,str(REPO/'scripts/pb01'))\nfrom pb01_window import validated_runtime_state, check_permit, field_socket\nNEW_LEASE, NEW_APPROVAL=validated_runtime_state(STATE)",
    )
    replace(
        "    m,pr=load(manifest),load(profile);",
        "    if (start,end,sha(manifest.read_bytes()),sha(profile.read_bytes()),sha(ready_receipt.read_bytes()))!=(NEW_LEASE['not_before'],NEW_LEASE['not_after'],NEW_APPROVAL['manifest_sha256'],NEW_APPROVAL['profile_sha256'],NEW_APPROVAL['ready_sha256']): raise ValueError('Fresh handoff mismatch')\n    m,pr=load(manifest),load(profile);",
    )
    replace(
        "'owner_turn':'01a25a22-adff-7731-a2bc-b0bc8100b73b'",
        "'owner_turn':NEW_APPROVAL['human_approval_reference']",
    )
    replace(
        "permit=load(STATE/'permit.json'); pinned=",
        "permit=load(STATE/'permit.json'); check_permit(STATE,permit); pinned=",
    )
    replace(
        "threading.Thread(target=stop_local,daemon=True).start();s.run()",
        "threading.Thread(target=stop_local,daemon=True).start()\n        with field_socket(s,STATE) as sock: s.run(sockets=[sock])",
    )
    compile(code, "field_runtime.py", "exec")
    compile(refs["local_client.py"].read_bytes(), "local_client.py", "exec")
    return code.encode("utf8"), refs["local_client.py"].read_bytes()


def stage_files(incoming):
    from pb01_ctl import free_slot

    shape()
    wid, lease, a = bind_approval(incoming, datetime.now(UTC))
    code, client = rendered()
    with lock_at(OPS / "switch.lock"):
        need(
            read(OPS / "position.json")["state"] == "parked",
            "No positive local release",
        )
        free_slot()
        new = LAB / "approved-windows"
        new.mkdir(exist_ok=True)
        need(new.resolve(strict=True) == new, "Redirected staging path")
        folder = new / wid
        folder.mkdir()
        hf = folder / "handoff"
        hf.mkdir()
        for k in (
            "operator-approval.json",
            "lease-approved.json",
            "device-ready-original.json",
            "manifest.raw.json",
            "profile.json",
        ):
            with (hf / k).open("xb") as f:
                f.write((incoming / k).read_bytes())
        need(
            bind_approval(hf, datetime.now(UTC)) == (wid, lease, a),
            "Incoming evidence changed while staging",
        )
        for k, data in [("field_runtime.py", code), ("local_client.py", client)]:
            with (folder / k).open("xb") as f:
                f.write(data)
        return {"staged": str(folder), "wire_requests": 0, "permit_created": False}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-sources")
    sub.add_parser("stage-files").add_argument("new_handoff", type=Path)
    args = parser.parse_args()
    if args.cmd == "check-sources":
        code, client = rendered()
        print(
            json.dumps(
                {
                    "sampled": now(),
                    "compiled_in_memory": True,
                    "reviewed_sources": FINGERPRINTS,
                    "rendered_bytes": [len(code), len(client)],
                    "field_runner_executed": False,
                    "permit_created": False,
                },
                indent=2,
            )
        )
    else:
        print(json.dumps(stage_files(args.new_handoff), ensure_ascii=False))
