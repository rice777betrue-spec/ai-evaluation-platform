"""Local-only authenticated IPC, with explicit Windows pipe DACL and no pickle."""

import os
import re
from multiprocessing.connection import Listener, answer_challenge, deliver_challenge
from threading import Timer

from .pki import require


def listener(address, authkey, allowed_sids):
    if os.name != "nt":
        require(os.path.isabs(address))
        return Listener(address, family="AF_UNIX", authkey=authkey)
    import ctypes
    from ctypes import wintypes
    from multiprocessing.connection import BUFSIZE, PipeListener

    require(
        allowed_sids and all(re.fullmatch(r"S-\d+(?:-\d+)+", s) for s in allowed_sids),
        "explicit local service SIDs required",
    )
    require(address.startswith("\\\\.\\pipe\\ai-eval-cert-"))
    # Deny network logons independently of the kernel remote-client rejection.
    sddl = "D:P(D;;GA;;;NU)(A;;GA;;;SY)" + "".join(
        "(A;;GA;;;" + s + ")" for s in sorted(set(allowed_sids))
    )
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD),
    ]
    convert.restype = wintypes.BOOL

    class SA(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    create = kernel.CreateNamedPipeW
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(SA),
    ]
    create.restype = wintypes.HANDLE
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p

    class Restricted(PipeListener):
        def _new_handle(self, first=False):
            descriptor = ctypes.c_void_p()
            if not convert(sddl, 1, ctypes.byref(descriptor), None):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                attrs = SA(ctypes.sizeof(SA), descriptor, False)
                flags = (
                    0x3 | 0x40000000 | (0x00080000 if first else 0)
                )  # duplex/overlapped/first
                mode = (
                    0x4 | 0x2 | 0x8
                )  # message/read-message/PIPE_REJECT_REMOTE_CLIENTS
                handle = create(
                    self._address,
                    flags,
                    mode,
                    255,
                    BUFSIZE,
                    BUFSIZE,
                    0,
                    ctypes.byref(attrs),
                )
                if handle == wintypes.HANDLE(-1).value:
                    raise ctypes.WinError(ctypes.get_last_error())
                return int(handle)
            finally:
                kernel.LocalFree(descriptor)

    class Authenticated(Listener):
        def accept(self):
            conn = self._listener.accept()
            timeout = Timer(5, conn.close)
            timeout.daemon = True
            timeout.start()
            try:
                deliver_challenge(conn, self._authkey)
                answer_challenge(conn, self._authkey)
                return conn
            except BaseException:
                conn.close()
                raise
            finally:
                timeout.cancel()

    value = object.__new__(Authenticated)
    value._listener = Restricted(address)
    value._authkey = authkey
    return value
