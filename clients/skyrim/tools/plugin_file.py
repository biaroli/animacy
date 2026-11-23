"""Read and write Skyrim plugin files (.esp): records, groups and subrecords.

Only what Animacy.esp needs: uncompressed records, top-level groups and topic-children groups.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

FORM_VERSION = 44  # Skyrim Special Edition


def zstring(text: str) -> bytes:
    return text.encode("utf-8") + b"\0"


def sub(kind: str, data: bytes) -> bytes:
    if len(data) > 0xFFFF:
        raise ValueError(f"{kind} is too long for a subrecord")
    return kind.encode("ascii") + struct.pack("<H", len(data)) + data


def u8(value: int) -> bytes:
    return struct.pack("<B", value)


def u16(value: int) -> bytes:
    return struct.pack("<H", value)


def u32(value: int) -> bytes:
    return struct.pack("<I", value)


def i32(value: int) -> bytes:
    return struct.pack("<i", value)


def f32(value: float) -> bytes:
    return struct.pack("<f", value)


def record(kind: str, form_id: int, subrecords: list[bytes], flags: int = 0) -> bytes:
    body = b"".join(subrecords)
    header = kind.encode("ascii") + struct.pack("<IIIIHH", len(body), flags, form_id, 0, FORM_VERSION, 0)
    return header + body


def group(label: bytes | int, group_type: int, content: bytes) -> bytes:
    raw_label = label if isinstance(label, bytes) else struct.pack("<I", label)
    return b"GRUP" + struct.pack("<I", 24 + len(content)) + raw_label + struct.pack("<IHHI", group_type, 0, 0, 0) + content


def condition(function: int, value: float, param1: int = 0, param2: int = 0, op: int = 0,
              run_on: int = 0, reference: int = 0) -> bytes:
    """CTDA: `op` 0 is ==, 1 !=, 2 >, 3 >=, 4 <, 5 <=; `run_on` 0 is the subject (the speaker), 2 a reference."""
    data = struct.pack("<B3sfHHIIIIi", op << 5, b"\0\0\0", value, function, 0, param1, param2, run_on, reference, -1)
    return sub("CTDA", data)


@dataclass
class Record:
    kind: str
    form_id: int
    flags: int
    subrecords: list[tuple[str, bytes]] = field(default_factory=list)
    parent_topic: int = 0  # for INFO records: the DIAL that owns them

    def get(self, kind: str) -> bytes | None:
        return next((data for name, data in self.subrecords if name == kind), None)

    def all(self, kind: str) -> list[bytes]:
        return [data for name, data in self.subrecords if name == kind]

    def text(self, kind: str) -> str:
        data = self.get(kind)
        return data.rstrip(b"\0").decode("utf-8") if data is not None else ""


def parse_subrecords(body: bytes) -> list[tuple[str, bytes]]:
    out, pos = [], 0
    while pos + 6 <= len(body):
        kind = body[pos:pos + 4].decode("ascii")
        size = struct.unpack_from("<H", body, pos + 4)[0]
        out.append((kind, body[pos + 6:pos + 6 + size]))
        pos += 6 + size
    if pos != len(body):
        raise ValueError("subrecords do not fill the record")
    return out


def read_plugin(data: bytes) -> tuple[Record, list[Record], list[tuple[bytes, int]]]:
    """The header record, every record in file order, and every group as (label, type)."""
    if data[:4] != b"TES4":
        raise ValueError("not a Skyrim plugin")
    size, flags, form_id = struct.unpack_from("<III", data, 4)
    header = Record("TES4", form_id, flags, parse_subrecords(data[24:24 + size]))
    records: list[Record] = []
    groups: list[tuple[bytes, int]] = []

    def walk(start: int, end: int, topic: int) -> None:
        pos = start
        while pos < end:
            kind = data[pos:pos + 4]
            size = struct.unpack_from("<I", data, pos + 4)[0]
            if kind == b"GRUP":
                label, group_type = data[pos + 8:pos + 12], struct.unpack_from("<I", data, pos + 12)[0]
                groups.append((label, group_type))
                walk(pos + 24, pos + size, struct.unpack("<I", label)[0] if group_type == 7 else topic)
                pos += size
                continue
            rec_flags, rec_id = struct.unpack_from("<II", data, pos + 8)
            body = data[pos + 24:pos + 24 + size]
            if rec_flags & 0x00040000:
                body = zlib.decompress(body[4:])
            records.append(Record(kind.decode("ascii"), rec_id, rec_flags, parse_subrecords(body),
                                  topic if kind == b"INFO" else 0))
            pos += 24 + size
        if pos != end:
            raise ValueError("a group does not end where its size says")

    walk(24 + size, len(data), 0)
    return header, records, groups
