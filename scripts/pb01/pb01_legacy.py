"""One-time normal Ctrl+C for the OWN legacy Uvicorn console, never a process kill.

No PID or signal CLI parameter. Refuse shared/unverifiable consoles. No retry.
The caller holds the transition lock and must independently prove clean shutdown.
"""

import ctypes
import os
import sys
from ctypes import wintypes as w

from pb01_lab import LAB, OPS, need, now, publish, read
from pb01_owner import slot


def exclusive_members(members, owner, helper):
    expected = {m["pid"] for m in owner["members"]} | {helper}
    need(
        len(members) == len(expected) and set(members) == expected,
        "Legacy console is not exclusively owned by the identified service; no event",
    )


def one_normal_interrupt():
    evidence = read(OPS / "legacy-handoff.json")
    owner = slot()
    need(
        owner and owner["mode"] == "legacy" and owner == evidence["owner"],
        "Legacy owner changed",
    )
    log = (LAB / "logs/service.err").read_bytes()
    need(
        b"Press CTRL+C to quit" in log
        and f"Started server process [{owner['listener_pid']}]".encode() in log,
        "Normal legacy shutdown path not advertised",
    )
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, args in {
        "AttachConsole": [w.DWORD],
        "FreeConsole": [],
        "SetConsoleCtrlHandler": [ctypes.c_void_p, w.BOOL],
        "GenerateConsoleCtrlEvent": [w.DWORD, w.DWORD],
        "GetConsoleProcessList": [ctypes.POINTER(w.DWORD), w.DWORD],
    }.items():
        fn = getattr(k, name)
        fn.argtypes = args
        fn.restype = w.DWORD if name == "GetConsoleProcessList" else w.BOOL
    k.FreeConsole()  # detach ONLY this short-lived helper from its own console, if any
    need(
        k.AttachConsole(owner["listener_pid"]),
        "Cannot attach to own dedicated console without elevation; stop",
    )
    try:
        need(
            k.SetConsoleCtrlHandler(None, True), "Cannot ignore Ctrl+C in helper; stop"
        )

        def check_members():
            a = (w.DWORD * 32)()
            n = k.GetConsoleProcessList(a, len(a))
            need(0 < n <= len(a), "Unverified console membership")
            members = list(a[:n])
            exclusive_members(members, owner, os.getpid())
            return sorted(members)

        members = check_members()
        # Exclusive receipt prohibits sending another interrupt, including after an uncertain result.
        publish(
            OPS / "legacy-interrupt-intent.json",
            {
                "sampled": now(),
                "owner": owner,
                "console_members": members,
                "normal_event": "CTRL_C_EVENT",
                "max_events": 1,
            },
        )
        check_members()
        need(
            k.GenerateConsoleCtrlEvent(0, 0),
            "Windows did not accept console Ctrl+C; do not repeat",
        )
        publish(
            OPS / "legacy-interrupt-sent.json",
            {
                "sampled": now(),
                "listener_pid": owner["listener_pid"],
                "normal_console_event": 1,
                "forced_end": False,
            },
        )
    finally:
        k.FreeConsole()


if __name__ == "__main__":
    need(sys.argv[1:] == ["legacy-console-once"], "Use the PB-01 controller")
    one_normal_interrupt()
