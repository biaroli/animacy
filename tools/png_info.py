"""Print size, colour type and how much of each PNG is transparent or opaque white (samples every 7th pixel).

usage: python tools/png_info.py <png or folder> ...
"""
from __future__ import annotations

import pathlib
import struct
import sys
import zlib


def chunks(data: bytes):
    pos = 8
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        yield kind, data[pos + 8:pos + 8 + length]
        pos += 12 + length


def rows(width: int, height: int, channels: int, raw: bytes):
    stride = width * channels
    prev = bytearray(stride)
    pos = 0
    for _ in range(height):
        kind = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        for x in range(stride):
            a = line[x - channels] if x >= channels else 0
            b = prev[x]
            c = prev[x - channels] if x >= channels else 0
            if kind == 1:
                line[x] = (line[x] + a) & 255
            elif kind == 2:
                line[x] = (line[x] + b) & 255
            elif kind == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif kind == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        yield line


def describe(path: pathlib.Path) -> str:
    data = path.read_bytes()
    width, height, depth, colour = struct.unpack(">IIBB", data[16:26])
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(colour)
    if depth != 8 or channels is None:
        return f"{path.name}: {width}x{height} depth {depth} colour type {colour} (not sampled)"
    raw = zlib.decompress(b"".join(body for kind, body in chunks(data) if kind == b"IDAT"))
    transparent = white = total = 0
    for y, line in enumerate(rows(width, height, channels, raw)):
        if y % 7:
            continue
        for x in range(0, width, 7):
            px = line[x * channels:(x + 1) * channels]
            total += 1
            if channels in (2, 4) and px[-1] < 16:
                transparent += 1
            elif min(px[:3] if channels >= 3 else px[:1]) > 245:
                white += 1
    return (f"{path.name}: {width}x{height} colour type {colour} ({'with' if channels in (2, 4) else 'no'} alpha), "
            f"transparent {transparent * 100 // total}%, opaque white {white * 100 // total}%")


def main() -> None:
    for arg in sys.argv[1:]:
        target = pathlib.Path(arg)
        for path in sorted(target.glob("*.png")) if target.is_dir() else [target]:
            print(describe(path))


if __name__ == "__main__":
    main()
