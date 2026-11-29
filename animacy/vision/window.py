"""Capture a Windows game's client area and encode it as a bounded PNG."""
from __future__ import annotations

import ctypes
import os
import struct
import zlib
from ctypes import wintypes as w


def _window_title(user, hwnd) -> str:
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(512)
    user.GetWindowTextW(hwnd, buf, len(buf))
    return buf.value


def _user32():
    user = ctypes.WinDLL("user32", use_last_error=True)
    signatures = {
        "GetForegroundWindow": ([], w.HWND),
        "GetWindowTextW": ([w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
        "GetClientRect": ([w.HWND, ctypes.POINTER(w.RECT)], w.BOOL),
        "GetDC": ([w.HWND], w.HDC), "ReleaseDC": ([w.HWND, w.HDC], ctypes.c_int),
        "IsIconic": ([w.HWND], w.BOOL), "IsWindowVisible": ([w.HWND], w.BOOL),
        "PrintWindow": ([w.HWND, w.HDC, w.UINT], w.BOOL),
        "GetAsyncKeyState": ([ctypes.c_int], ctypes.c_short),
    }
    for name, (args, result) in signatures.items():
        fn = getattr(user, name)
        fn.argtypes, fn.restype = args, result
    return user


def _matches_title(wanted: str, actual: str) -> bool:
    actual = actual.casefold()
    compact = wanted.replace(" ", "")
    if compact in ("fallout4", "fallout4vr", "skyrimspecialedition", "skyrimvr"):
        return actual.strip().replace(" ", "") == compact
    return wanted in actual


def key_source(title: str):
    """Poll a key while the matching game window is foreground."""
    if os.name != "nt":
        return lambda _key: False
    user = _user32()
    lookup = title.casefold()

    def down(key: int) -> bool:
        if lookup and not _matches_title(lookup, _window_title(user, user.GetForegroundWindow())):
            return False
        return bool(user.GetAsyncKeyState(key) & 0x8000)

    return down


def png_rgb(width: int, height: int, bgra: bytes) -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    rows = bytearray()
    stride = width * 4
    if len(bgra) != stride * height:
        raise ValueError("Unexpected screenshot size")
    for offset in range(0, len(bgra), stride):
        pixel_row = bgra[offset:offset + stride]
        scanline = bytearray(width * 3 + 1)
        scanline[1::3] = pixel_row[2::4]
        scanline[2::3] = pixel_row[1::4]
        scanline[3::3] = pixel_row[0::4]
        rows.extend(scanline)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 3)) + chunk(b"IEND", b"")


def _find(user, title: str):
    wanted = title.casefold()
    foreground = user.GetForegroundWindow()
    if _matches_title(wanted, _window_title(user, foreground)):
        return foreground
    callback_type = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    result = None

    @callback_type
    def collect(hwnd, _):
        nonlocal result
        if user.IsWindowVisible(hwnd) and _matches_title(wanted, _window_title(user, hwnd)):
            result = hwnd
            return False
        return True

    user.EnumWindows.argtypes = (callback_type, w.LPARAM)
    user.EnumWindows.restype = w.BOOL
    user.EnumWindows(collect, 0)
    return result


def capture_window(title: str, max_size: int) -> bytes | None:
    if os.name != "nt" or not title.strip():
        return None
    user = _user32()
    window = _find(user, title.strip())
    rect = w.RECT()
    if not window or user.IsIconic(window) or not user.GetClientRect(window, ctypes.byref(rect)):
        return None
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if not 0 < width <= 8192 or not 0 < height <= 8192:
        return None
    scale = min(1, max_size / max(width, height))
    target_w, target_h = max(1, round(width * scale)), max(1, round(height * scale))

    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    signatures = {
        "CreateCompatibleDC": ([w.HDC], w.HDC),
        "CreateCompatibleBitmap": ([w.HDC, ctypes.c_int, ctypes.c_int], w.HBITMAP),
        "SelectObject": ([w.HDC, w.HANDLE], w.HANDLE),
        "DeleteObject": ([w.HANDLE], w.BOOL), "DeleteDC": ([w.HDC], w.BOOL),
        "SetStretchBltMode": ([w.HDC, ctypes.c_int], ctypes.c_int),
        "StretchBlt": ([w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HDC,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.DWORD], w.BOOL),
        "GetDIBits": ([w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT], ctypes.c_int),
    }
    for name, (args, result) in signatures.items():
        fn = getattr(gdi, name)
        fn.argtypes, fn.restype = args, result
    screen = user.GetDC(window)
    if not screen:
        return None
    source = gdi.CreateCompatibleDC(screen)
    output = gdi.CreateCompatibleDC(screen)
    large = gdi.CreateCompatibleBitmap(screen, width, height)
    small = gdi.CreateCompatibleBitmap(screen, target_w, target_h)
    saved_large = saved_small = None
    try:
        if not (source and output and large and small):
            return None
        saved_large = gdi.SelectObject(source, large)
        saved_small = gdi.SelectObject(output, small)
        if not user.PrintWindow(window, source, 3):  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            return None
        gdi.SetStretchBltMode(output, 4)  # HALFTONE
        if not gdi.StretchBlt(output, 0, 0, target_w, target_h, source, 0, 0, width, height, 0x00CC0020):
            return None
        gdi.SelectObject(output, saved_small)
        saved_small = None
        info = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, target_w, -target_h, 1, 32, 0,
                                                        target_w * target_h * 4, 0, 0, 0, 0))
        pixels = ctypes.create_string_buffer(target_w * target_h * 4)
        if gdi.GetDIBits(screen, small, 0, target_h, pixels, info, 0) != target_h:
            return None
        raw = pixels.raw
        if not (any(raw[::4]) or any(raw[1::4]) or any(raw[2::4])):
            return None
        return png_rgb(target_w, target_h, raw)
    finally:
        if saved_large:
            gdi.SelectObject(source, saved_large)
        if saved_small:
            gdi.SelectObject(output, saved_small)
        for handle in (large, small):
            if handle:
                gdi.DeleteObject(handle)
        for handle in (source, output):
            if handle:
                gdi.DeleteDC(handle)
        user.ReleaseDC(window, screen)
