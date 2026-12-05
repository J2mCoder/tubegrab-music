"""Génère static/favicon.ico (icône du raccourci Bureau) sans dépendance externe.

Dessin : carré arrondi dégradé rouge/orange + triangle play blanc.
Rendu en supersampling puis encodage ICO (DIB 32 bits, plusieurs tailles).
"""

from __future__ import annotations

import os
import struct

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT = os.path.join(BASE_DIR, "static", "favicon.ico")
SIZES = (16, 24, 32, 48, 64, 128, 256)
SS = 4  # supersampling

C1 = (255, 45, 85)
C2 = (255, 122, 69)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _sign(px: float, py: float, a: tuple[float, float], b: tuple[float, float]) -> float:
    return (px - b[0]) * (a[1] - b[1]) - (a[0] - b[0]) * (py - b[1])


def _in_triangle(px: float, py: float, a, b, c) -> bool:
    d1 = _sign(px, py, a, b)
    d2 = _sign(px, py, b, c)
    d3 = _sign(px, py, c, a)
    has_neg = d1 < 0 or d2 < 0 or d3 < 0
    has_pos = d1 > 0 or d2 > 0 or d3 > 0
    return not (has_neg and has_pos)


def render(size: int) -> bytearray:
    s = size * SS
    pixels = bytearray(s * s * 4)
    radius = s * 0.22
    limit = s - 1
    p1 = (s * 0.37, s * 0.27)
    p2 = (s * 0.75, s * 0.50)
    p3 = (s * 0.37, s * 0.73)

    for y in range(s):
        row = y * s
        for x in range(s):
            # distance au carré arrondi
            cx = radius if x < radius else (limit - radius if x > limit - radius else x)
            cy = radius if y < radius else (limit - radius if y > limit - radius else y)
            if (x - cx) ** 2 + (y - cy) ** 2 > radius * radius:
                continue

            t = (x + y) / (2 * limit)
            r = int(_lerp(C1[0], C2[0], t))
            g = int(_lerp(C1[1], C2[1], t))
            b = int(_lerp(C1[2], C2[2], t))

            if _in_triangle(x, y, p1, p2, p3):
                r = g = b = 255

            i = (row + x) * 4
            pixels[i] = r
            pixels[i + 1] = g
            pixels[i + 2] = b
            pixels[i + 3] = 255

    # downsample
    out = bytearray(size * size * 4)
    n = SS * SS
    for oy in range(size):
        for ox in range(size):
            rr = gg = bb = aa = 0
            for sy in range(SS):
                base = ((oy * SS + sy) * s + ox * SS) * 4
                for sx in range(SS):
                    i = base + sx * 4
                    rr += pixels[i]
                    gg += pixels[i + 1]
                    bb += pixels[i + 2]
                    aa += pixels[i + 3]
            j = (oy * size + ox) * 4
            out[j] = rr // n
            out[j + 1] = gg // n
            out[j + 2] = bb // n
            out[j + 3] = aa // n

    return out


def to_dib(pixels: bytearray, size: int) -> bytes:
    header = struct.pack(
        "<IiiHHIIiiII",
        40,            # biSize
        size,          # biWidth
        size * 2,      # biHeight (XOR + AND)
        1,             # biPlanes
        32,            # biBitCount
        0,             # biCompression
        size * size * 4,
        0, 0, 0, 0,
    )
    rows = []
    for y in range(size - 1, -1, -1):
        row = bytearray()
        for x in range(size):
            i = (y * size + x) * 4
            r, g, b, a = pixels[i], pixels[i + 1], pixels[i + 2], pixels[i + 3]
            row += bytes((b, g, r, a))
        rows.append(bytes(row))
    mask_stride = ((size + 31) // 32) * 4
    mask = bytes(mask_stride * size)  # 0 = opaque, l'alpha gère les coins
    return header + b"".join(rows) + mask


def main() -> None:
    images = []
    for size in SIZES:
        print(f"  rendu {size}x{size}…")
        images.append((size, to_dib(render(size), size)))

    count = len(images)
    offset = 6 + 16 * count
    directory = bytearray()
    payload = bytearray()

    for size, data in images:
        directory += struct.pack(
            "<BBBBHHII",
            size if size < 256 else 0,
            size if size < 256 else 0,
            0, 0, 1, 32, len(data), offset,
        )
        payload += data
        offset += len(data)

    with open(OUTPUT, "wb") as handle:
        handle.write(struct.pack("<HHH", 0, 1, count))
        handle.write(directory)
        handle.write(payload)

    print(f"OK -> {OUTPUT} ({os.path.getsize(OUTPUT)} octets)")


if __name__ == "__main__":
    main()
