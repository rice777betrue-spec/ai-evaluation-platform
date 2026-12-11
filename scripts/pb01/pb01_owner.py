"""Identify only the dedicated PRE-002B slot; ambiguous evidence is a veto."""

import ctypes
import json
import re
import shutil
import subprocess
import sys
from ctypes import wintypes as wt
from pathlib import Path

from pb01_lab import HERE, LAB, LEGACY, MODES, REPO, Refuse, need


def inventory():
    exe = shutil.which("pwsh.exe")
    need(exe, "PowerShell 7 not found")
    p = subprocess.run(
        [exe, "-NoProfile", "-NonInteractive", "-File", str(HERE / "inventory.ps1")],
        capture_output=True,
        check=False,
        timeout=25,
    )
    need(
        p.returncode == 0, "Windows listener/owner inventory unavailable; do not switch"
    )
    return json.loads(p.stdout.decode("utf-8-sig"))


def argv(cmd):
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    split = shell.CommandLineToArgvW
    split.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    split.restype = ctypes.POINTER(wt.LPWSTR)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    n = ctypes.c_int()
    a = split(cmd, ctypes.byref(n))
    need(a, "Windows command line not readable")
    try:
        return list(a[: n.value])
    finally:
        kernel.LocalFree(a)


def identify(raw):
    L = raw["listeners"]
    procs = raw["processes"]
    if not L and not procs:
        return None
    need(
        len(L) == 1 and L[0]["address"] == "127.0.0.1",
        "Slot is not a single loopback listener, or process is still starting/stopping",
    )
    pid = L[0]["pid"]
    byid = {p["pid"]: p for p in procs}
    need(pid in byid, "8126 has an unrecognized listener; never signal it")
    child = byid[pid]
    parent = byid.get(child["parent"])
    family = [child] + ([parent] if parent else [])
    need(
        len(byid) == len(family) and all(p["same_user"] for p in family),
        "Mixed owners or more than one candidate service",
    )
    need(Path(child["exe"]) == Path(sys._base_executable), "Wrong listener executable")
    need(
        parent is None or Path(parent["exe"]) == Path(sys.executable),
        "Wrong venv launcher executable",
    )
    args = argv(child["cmd"])
    need(all(argv(p["cmd"]) == args for p in family), "Launcher and worker disagree")
    need(
        len(args) > 4
        and Path(args[0]) == Path(sys.executable)
        and args[1:4] == ["-B", "-X", "utf8"],
        "Unrecognized Python invocation",
    )
    if args[4:] == [str(LEGACY), str(REPO), str(LAB), "serve", "8126"]:
        mode = "legacy"
        gen = None
        need(
            parent is not None
            and int((LAB / "runtime/launcher.pid").read_text("utf-8-sig").strip())
            == parent["pid"],
            "Legacy launcher receipt mismatch",
        )
    elif (
        len(args) == 8
        and Path(args[4]) == HERE / "pb01_host.py"
        and args[5] == "serve"
        and args[6] in MODES
        and re.fullmatch(r"[0-9a-f]{32}", args[7])
    ):
        mode, gen = args[6:]
    else:
        raise Refuse("Unrecognized service command; no stop or start")
    return {
        "mode": mode,
        "generation": gen,
        "listener_pid": pid,
        "listener_address": L[0]["address"],
        "born": child["born"],
        "members": [
            {
                "pid": p["pid"],
                "born": p["born"],
                "role": "server" if p is child else "venv-launcher",
            }
            for p in family
        ],
    }


def slot():
    return identify(inventory())
