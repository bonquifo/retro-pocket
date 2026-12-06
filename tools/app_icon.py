#!/usr/bin/env python3
"""Retro Pocket's app icon: the logo on a rounded-square plate, as .icns (Mac apps) or .ico (the library window).

    python tools/app_icon.py RetroPocket.icns      # what tools/build_macos.py puts in each app
    python tools/app_icon.py icon.png --size 1024  # one size, to look at

Plain Python (zlib for PNG), so the icon is made at build time on any OS from
logo.py's pixel maps. The plate follows the shape and margins of Apple's app
icon template: 824 of 1024 units with rounded corners. The logo sits on it at a
whole number of icon pixels per logo pixel, so its pixel art stays sharp: 16
at 1024, 8 at 512, down to 1 at 64. The 32-pixel image is the 64 averaged down.
"""
import argparse
import math
from pathlib import Path
import struct
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import logo  # noqa: E402

PLATE = (100 / 1024, 185.4 / 1024)  # Margin and corner radius, as fractions of the icon's size
PLATE_TOP, PLATE_BOTTOM = '#2e405a', '#172130'  # A gentle vertical gradient, darkest at the bottom
RIM, RIM_WIDTH = '#56708f', 5 / 1024           # A lighter edge, so the plate shows on a dark Dock
SHADOW = (0.34, 12 / 1024, 26 / 1024)          # Drop shadow: opacity, offset down and blur
# (type, pixels) as macOS reads them: 16, 32, 128, 256 and 512 points, each also at 2x.
ICNS_IMAGES = (('ic11', 32), ('ic12', 64), ('ic07', 128), ('ic13', 256), ('ic08', 256), ('ic14', 512),
               ('ic09', 512), ('ic10', 1024))


def _rgb(colour):
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def _distance(x, y, size):
    """From the centre of pixel (x, y) to the plate's edge, in pixels: negative inside."""
    margin, radius = PLATE[0] * size, PLATE[1] * size
    half = size / 2 - margin
    qx = abs(x + 0.5 - size / 2) - (half - radius)
    qy = abs(y + 0.5 - size / 2) - (half - radius)
    return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - radius


def _clamp(value):
    return min(1.0, max(0.0, value))


def _pixel(x, y, size, fill):
    """The plate (with its rim) over its shadow at pixel (x, y): RGBA bytes."""
    distance = _distance(x, y, size)
    plate = _clamp(0.5 - distance)
    opacity, offset, blur = SHADOW
    shadow = opacity * _clamp(1 - _distance(x, y - offset * size, size) / (blur * size)) ** 2
    alpha = plate + shadow * (1 - plate)
    if alpha <= 0:
        return b'\0\0\0\0'
    rim = _clamp(RIM_WIDTH * size + 0.5 + distance)  # 1 at the edge, fading inwards
    colour = [f + (r - f) * rim for f, r in zip(fill, _rgb(RIM))]
    # The shadow is black: only the plate brings colour.
    return bytes(round(c * plate / alpha) for c in colour) + bytes((round(255 * alpha),))


def render(size):
    """The icon as RGBA bytes, ``size`` pixels square (a multiple of 64, or 32)."""
    if size == 32:
        return _halve(render(64), 64)
    if size % 64:
        raise ValueError(f'no {size}-pixel icon: use 32 or a multiple of 64')
    pixels = bytearray(size * size * 4)
    top, bottom = _rgb(PLATE_TOP), _rgb(PLATE_BOTTOM)
    half = size // 2
    for y in range(size):
        shade = y / (size - 1)
        fill = [a + (b - a) * shade for a, b in zip(top, bottom)]
        row = bytearray()
        for x in range(half):  # The plate is symmetric: work out the left half, mirror the right.
            row += _pixel(x, y, size, fill)
        right = bytearray()
        for x in range(half - 1, -1, -1):
            right += row[x * 4:x * 4 + 4]
        pixels[y * size * 4:(y + 1) * size * 4] = row + right
    cell = size // 64  # Icon pixels per logo pixel
    left, top_y = (size - logo.WIDTH * cell) // 2, (size - logo.HEIGHT * cell) // 2
    for ly, line in enumerate(logo.pixels()):
        for lx, colour in enumerate(line):
            if colour is None:
                continue
            block = (bytes(_rgb(colour)) + b'\xff') * cell
            for dy in range(cell):
                start = ((top_y + ly * cell + dy) * size + left + lx * cell) * 4
                pixels[start:start + len(block)] = block
    return bytes(pixels)


def _halve(pixels, size):
    """Average 2x2 blocks, weighting colour by alpha so edges don't darken."""
    out = bytearray()
    half = size // 2
    for y in range(half):
        for x in range(half):
            total = [0, 0, 0, 0]
            for dy in (0, 1):
                for dx in (0, 1):
                    i = ((2 * y + dy) * size + 2 * x + dx) * 4
                    alpha = pixels[i + 3]
                    for c in range(3):
                        total[c] += pixels[i + c] * alpha
                    total[3] += alpha
            alpha = total[3]
            out += bytes(round(total[c] / alpha) if alpha else 0 for c in range(3)) + bytes((round(alpha / 4),))
    return bytes(out)


def png(pixels, size):
    """RGBA bytes as a PNG file."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    stride = size * 4
    raw = b''.join(b'\0' + pixels[y * stride:(y + 1) * stride] for y in range(size))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def icns():
    """The .icns file: PNG images for every size Finder and the Dock show."""
    images = {size: png(render(size), size) for size in {size for _, size in ICNS_IMAGES}}
    entries = [(kind.encode(), images[size]) for kind, size in ICNS_IMAGES]
    toc = b''.join(kind + struct.pack('>I', 8 + len(data)) for kind, data in entries)
    body = b'TOC ' + struct.pack('>I', 8 + len(toc)) + toc
    body += b''.join(kind + struct.pack('>I', 8 + len(data)) + data for kind, data in entries)
    return b'icns' + struct.pack('>I', 8 + len(body)) + body


ICO_SIZES = (32, 64, 128, 256)


def ico(sizes=ICO_SIZES):
    """A Windows .ico file (the library window's icon): PNG images, which Windows reads since Vista."""
    images = [(size, png(render(size), size)) for size in sizes]
    header = struct.pack('<HHH', 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, body = b'', b''
    for size, data in images:
        side = 0 if size >= 256 else size  # 0 means 256
        entries += struct.pack('<BBBBHHII', side, side, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    return header + entries + body


def read_icns(data):
    """[(type, data)] of an .icns file's entries; raises ValueError if it isn't one."""
    if len(data) < 8 or data[:4] != b'icns' or struct.unpack_from('>I', data, 4)[0] != len(data):
        raise ValueError('not an .icns file')
    entries, position = [], 8
    while position < len(data):
        if position + 8 > len(data):
            raise ValueError('damaged .icns file')
        kind, length = data[position:position + 4].decode('ascii'), struct.unpack_from('>I', data, position + 4)[0]
        if length < 8 or position + length > len(data):
            raise ValueError(f'damaged .icns entry {kind!r}')
        entries.append((kind, data[position + 8:position + length]))
        position += length
    return entries


def main(argv=None):
    parser = argparse.ArgumentParser(description="Make Retro Pocket's app icon.")
    parser.add_argument('output', type=Path, help='an .icns or .ico file, or with --size a .png')
    parser.add_argument('--size', type=int, help='write one PNG of this many pixels (32 or a multiple of 64)')
    args = parser.parse_args(argv)
    if args.size:
        args.output.write_bytes(png(render(args.size), args.size))
    elif args.output.suffix.lower() == '.ico':
        args.output.write_bytes(ico())
    else:
        args.output.write_bytes(icns())
    print(args.output)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
