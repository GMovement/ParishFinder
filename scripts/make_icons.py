"""Generate simple PWA PNG icons without third-party image libraries."""

import struct
import zlib
from pathlib import Path

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "app" / "static"


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def make_icon(size: int, target: Path) -> None:
    background = (24, 50, 79, 255)
    gold = (240, 217, 168, 255)
    center = size // 2
    bar = max(4, size // 10)
    length = size // 3
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            vertical = abs(x - center) <= bar // 2 and abs(y - center) <= length
            horizontal = abs(y - center) <= bar // 2 and abs(x - center) <= length
            row.extend(gold if vertical or horizontal else background)
        rows.append(bytes(row))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
        + _chunk(b"IEND", b"")
    )
    target.write_bytes(png)


if __name__ == "__main__":
    for dimension in (192, 512):
        make_icon(dimension, OUTPUT_DIR / f"icon-{dimension}.png")
    print(f"Wrote icons to {OUTPUT_DIR}")
