"""One-time 8112 migration: Ctrl+C ONLY to the independently verified exclusive console.

No terminate/kill, no fallback or retry. This deliberately identifies the December 8
legacy process; new installations use stop-daily.ps1, not this migration helper.
"""

import ctypes
import json
import os
import subprocess
import sys
from ctypes import wintypes as w
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "artifacts/runtime-8112"


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def identify():
    query = """$ErrorActionPreference='Stop'; $l=Get-NetTCPConnection -LocalPort 8112 -State Listen;
    @{listener=@($l|Select-Object -ExpandProperty OwningProcess -Unique); processes=@(Get-CimInstance Win32_Process | Where-Object {$_.ProcessId -in 54152,37232} | Select-Object ProcessId,ParentProcessId,CreationDate,ExecutablePath,CommandLine)}|ConvertTo-Json -Depth 5 -Compress"""
    data = json.loads(
        subprocess.check_output(
            ["pwsh", "-NoProfile", "-Command", query], text=True, encoding="utf-8"
        )
    )
    need(data["listener"] == [54152], "8112 listener identity changed")
    processes = {x["ProcessId"]: x for x in data["processes"]}
    need(
        set(processes) == {54152, 37232}
        and processes[54152]["ParentProcessId"] == 37232,
        "Legacy process family changed",
    )
    for p in processes.values():
        need("2026-12-08T10:44:0" in p["CreationDate"], "Legacy process was replaced")
        need(
            str(ROOT / ".venv/Scripts/python.exe").lower().replace("/", "\\")
            in p["CommandLine"].lower(),
            "Wrong source executable",
        )
        need(
            "app.main:app --host 127.0.0.1 --port 8112 --workers 1 --no-access-log"
            in p["CommandLine"],
            "Wrong service command",
        )
    return data


def main():
    need(sys.argv[1:] == ["normal-stop-once"], "Use explicit one-time migration action")
    receipt = RUNTIME / "legacy-normal-stop-intent.json"
    need(
        not receipt.exists(), "A shutdown intent already exists; inspect, do not resend"
    )
    owner = identify()
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.FreeConsole()
    need(
        k.AttachConsole(54152), "No access to the dedicated console; no service changed"
    )
    try:
        need(
            k.SetConsoleCtrlHandler(None, True),
            "Cannot protect helper from own console event",
        )
        a = (w.DWORD * 32)()
        n = k.GetConsoleProcessList(a, 32)
        members = list(a[:n])
        need(
            set(members) == {54152, 37232, os.getpid()} and len(members) == 3,
            "Console is shared; refusing signal",
        )
        data = dict(
            at=datetime.now(timezone.utc).isoformat(),
            owner=owner,
            console_members=members,
            normal_event="CTRL_C_EVENT",
            forced_kill=False,
        )
        with receipt.open("x", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        need(k.GenerateConsoleCtrlEvent(0, 0), "Event result uncertain; do not retry")
    finally:
        k.FreeConsole()


if __name__ == "__main__":
    main()
