"""Draw AshCode's icon (a red ember on black) and write windows/ashcode.ico plus a preview PNG.

Pure Python: shapes are rasterized with 4x4 supersampling, saved as PNG images inside the .ico.
    python windows/make_icon.py
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path
from typing import List, Tuple

HERE = Path(__file__).resolve().parent
BG = (14, 14, 16)
RIM = (70, 16, 22)
RED = (226, 38, 50)
ORANGE = (255, 110, 64)
CORE = (255, 196, 120)
SIZES = (256, 64, 48, 40, 32, 24, 20, 16)

Point = Tuple[float, float]


def bezier(p0: Point, p1: Point, p2: Point, p3: Point, n: int = 24) -> List[Point]:
    out = []
    for i in range(n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t ** 2, t ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return out


def flame(cx: float, cy: float, w: float, h: float, lean: float = 0.06) -> List[Point]:
    """A flame outline: a round base at (cx, cy) and a tip h above it, leaning right a little."""
    tip = (cx + lean * w, cy - h)
    right = (cx + w * 0.5, cy)
    left = (cx - w * 0.5, cy)
    pts = bezier(tip, (cx + w * 0.10, cy - h * 0.62), (cx + w * 0.62, cy - h * 0.48), right)
    # the base: a half circle underneath
    for i in range(1, 24):
        a = math.pi * i / 24
        pts.append((cx + math.cos(a) * w * 0.5, cy + math.sin(a) * w * 0.46))
    pts += bezier(left, (cx - w * 0.58, cy - h * 0.40), (cx - w * 0.02, cy - h * 0.55), tip)
    return pts


def inside(poly: List[Point], x: float, y: float) -> bool:
    hit = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi:
            hit = not hit
        j = i
    return hit


def rounded(x: float, y: float, r: float) -> float:
    """1 inside the rounded square (0..1 units), 0 outside."""
    qx, qy = max(abs(x - 0.5) - (0.5 - r), 0), max(abs(y - 0.5) - (0.5 - r), 0)
    return 1.0 if qx * qx + qy * qy <= r * r else 0.0


def render(size: int) -> bytes:
    ss = 4
    outer = flame(0.5, 0.66, 0.50, 0.56)
    middle = flame(0.5, 0.70, 0.32, 0.34, lean=0.02)
    core = flame(0.5, 0.74, 0.16, 0.16, lean=0.0)
    small = size <= 24
    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(ss):
                for sx in range(ss):
                    x = (px + (sx + 0.5) / ss) / size
                    y = (py + (sy + 0.5) / ss) / size
                    if not rounded(x, y, 0.22):
                        continue
                    edge = rounded(x, y, 0.22) and not rounded((x - 0.5) * 1.06 + 0.5, (y - 0.5) * 1.06 + 0.5, 0.22)
                    color = RIM if edge and not small else BG
                    if inside(outer, x, y):
                        color = RED
                        if inside(middle, x, y):
                            color = ORANGE
                            if inside(core, x, y) and not small:
                                color = CORE
                    acc[0] += color[0]
                    acc[1] += color[1]
                    acc[2] += color[2]
                    acc[3] += 255
            n = ss * ss
            alpha = acc[3] / n
            if alpha:
                row += bytes([int(acc[0] / (acc[3] / 255)), int(acc[1] / (acc[3] / 255)),
                              int(acc[2] / (acc[3] / 255)), int(alpha)])
            else:
                row += bytes(4)
        rows.append(bytes(row))
    return png(size, size, rows)


def png(w: int, h: int, rows: List[bytes]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + r for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico(images: List[Tuple[int, bytes]]) -> bytes:
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, blobs = b"", b""
    for size, data in images:
        entries += struct.pack("<BBBBHHII", 0 if size >= 256 else size, 0 if size >= 256 else size, 0, 0, 1, 32,
                               len(data), offset)
        blobs += data
        offset += len(data)
    return header + entries + blobs


def main() -> None:
    images = [(s, render(s)) for s in SIZES]
    (HERE / "ashcode.ico").write_bytes(ico(images))
    (HERE / "ashcode.png").write_bytes(images[0][1])
    print("wrote", HERE / "ashcode.ico", "and", HERE / "ashcode.png")


if __name__ == "__main__":
    main()
