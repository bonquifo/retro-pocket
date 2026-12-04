"""tools/app_icon.py: the Mac app icon, its PNG images and its .icns file."""
import os
from pathlib import Path
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import app_icon  # noqa: E402
import logo  # noqa: E402


def png_size(data):
    """(width, height) of a PNG, after checking its chunks and that its pixels decompress."""
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('no PNG signature')
    position, chunks = 8, {}
    while position < len(data):
        length, kind = struct.unpack_from('>I4s', data, position)
        body = data[position + 8:position + 8 + length]
        crc, = struct.unpack_from('>I', data, position + 8 + length)
        if zlib.crc32(kind + body) != crc:
            raise ValueError(f'bad CRC in {kind!r}')
        chunks[kind] = chunks.get(kind, b'') + body
        position += 12 + length
    width, height, depth, colour = struct.unpack_from('>IIBB', chunks[b'IHDR'])
    if (depth, colour) != (8, 6) or len(zlib.decompress(chunks[b'IDAT'])) != height * (1 + 4 * width):
        raise ValueError('not 8-bit RGBA, or the wrong amount of pixel data')
    return width, height


class AppIconTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.icns = app_icon.icns()

    def test_icns_has_every_size(self):
        entries = app_icon.read_icns(self.icns)
        self.assertEqual(entries[0][0], 'TOC ')
        self.assertEqual([kind for kind, _ in entries[1:]], [kind for kind, _ in app_icon.ICNS_IMAGES])
        for (kind, data), (_, size) in zip(entries[1:], app_icon.ICNS_IMAGES):
            with self.subTest(kind=kind):
                self.assertEqual(png_size(data), (size, size))

    def test_plate_logo_and_clear_corners(self):
        for size in (64, 1024):
            with self.subTest(size=size):
                pixels = app_icon.render(size)
                self.assertEqual(len(pixels), size * size * 4)

                def at(x, y):
                    i = (y * size + x) * 4
                    return tuple(pixels[i:i + 4])
                self.assertEqual(at(0, 0)[3], 0)          # Outside the plate
                self.assertEqual(at(size - 1, 0)[3], 0)
                self.assertEqual(at(size // 2, size * 12 // 100)[3], 255)  # On the plate, above the logo
                # A screen pixel of the logo, at a whole number of icon pixels per logo pixel.
                cell = size // 64
                left, top = (size - logo.WIDTH * cell) // 2, (size - logo.HEIGHT * cell) // 2
                x, y = left + (logo.DEVICE_X + 4) * cell, top + 3 * cell
                self.assertEqual(at(x, y), (*bytes.fromhex(logo.PALETTE['s'][1:]), 255))

    def test_small_image_is_the_64_averaged(self):
        pixels = app_icon.render(32)
        self.assertEqual(len(pixels), 32 * 32 * 4)
        self.assertEqual(pixels[3], 0)
        self.assertEqual(pixels[(16 * 32 + 16) * 4 + 3], 255)

    def test_sizes_it_cannot_draw_sharply(self):
        with self.assertRaises(ValueError):
            app_icon.render(100)

    def test_damaged_files_are_refused(self):
        for data in (b'', b'icns', b'icns\0\0\0\x09x', b'PNG' * 10, self.icns[:-1],
                     b'icns\0\0\0\x10ic10\0\0\0\x20'):
            with self.subTest(data=data[:12]):
                with self.assertRaises(ValueError):
                    app_icon.read_icns(data)

    def test_command_line(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'icon.png'
            with open(os.devnull, 'w') as quiet:
                stdout, sys.stdout = sys.stdout, quiet
                try:
                    app_icon.main([str(out), '--size', '64'])
                finally:
                    sys.stdout = stdout
            self.assertEqual(png_size(out.read_bytes()), (64, 64))


if __name__ == '__main__':
    unittest.main()
