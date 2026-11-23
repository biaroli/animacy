"""Lifetime of the optional Windows process that launched a bundled server."""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Callable, Iterator


@contextmanager
def parent_alive(pid: int | None) -> Iterator[Callable[[], bool]]:
    if pid is None:
        yield lambda: True
        return
    if os.name != "nt" or not 0 < pid <= 0xffffffff:
        raise ValueError("--parent-pid requires a valid Windows process ID")

    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    synchronize = 0x00100000
    wait_timeout = 258
    handle = kernel.OpenProcess(synchronize, False, pid)
    if not handle:
        if ctypes.get_last_error() != 87:  # ERROR_INVALID_PARAMETER if the caller has already exited
            raise ctypes.WinError(ctypes.get_last_error())
        yield lambda: False
        return
    try:
        yield lambda: kernel.WaitForSingleObject(handle, 0) == wait_timeout
    finally:
        kernel.CloseHandle(handle)
