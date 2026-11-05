# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""screen_image.py — a scope's TIFF screen as a PNG. python3 screen_image_test.py"""
import os
import struct
import sys
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import screen_image as si  # noqa: E402


def tiff(width, height, pixels, bits=8, compression=32773, photometric=1, order='MM'):
    e = '>' if order == 'MM' else '<'
    if bits == 1:
        rows = [bytes(sum((1 << (7 - i)) for i in range(8) if x + i < width and pixels[y * width + x + i])
                      for x in range(0, width, 8)) for y in range(height)]
    else:
        rows = [bytes(pixels[y * width:(y + 1) * width]) for y in range(height)]
    raw = b''.join(rows)
    if compression == 32773:                     # PackBits: literal runs of at most 128
        data = b''.join(bytes([len(raw[i:i + 128]) - 1]) + raw[i:i + 128] for i in range(0, len(raw), 128))
    else:
        data = raw
    entries = [(256, 3, width), (257, 3, height), (258, 3, bits), (259, 3, compression),
               (262, 3, photometric), (273, 4, 0), (277, 3, 1), (278, 4, height), (279, 4, len(data))]
    ifd = 8
    data_at = ifd + 2 + 12 * len(entries) + 4
    out = (b'MM\x00*' if order == 'MM' else b'II*\x00') + struct.pack(e + 'I', ifd) + struct.pack(e + 'H', len(entries))
    for tag, typ, val in entries:
        val = data_at if tag == 273 else val
        out += struct.pack(e + 'HHI', tag, typ, 1) + (struct.pack(e + 'HH', val, 0) if typ == 3 else struct.pack(e + 'I', val))
    return out + b'\x00\x00\x00\x00' + data


def decode_png(png):
    assert png[:8] == b'\x89PNG\r\n\x1a\n'
    i, idat, width, height = 8, b'', 0, 0
    while i < len(png):
        n = struct.unpack('>I', png[i:i + 4])[0]
        kind, data = png[i + 4:i + 8], png[i + 8:i + 8 + n]
        if kind == b'IHDR':
            width, height = struct.unpack('>II', data[:8])
        if kind == b'IDAT':
            idat += data
        i += 12 + n
    raw = zlib.decompress(idat)
    return width, height, [raw[y * (width + 1) + 1:(y + 1) * (width + 1)] for y in range(height)]


class Convert(unittest.TestCase):
    def test_packbits_8bit_grey_big_endian_the_54641d_case(self):
        px = [(x * 7 + y * 3) % 256 for y in range(5) for x in range(300)]
        w, h, rows = decode_png(si.to_png(tiff(300, 5, px), 'tiff'))
        self.assertEqual((w, h), (300, 5))
        self.assertEqual(list(rows[2]), px[600:900])

    def test_uncompressed_little_endian_white_is_zero(self):
        px = [10, 20, 30, 40, 50, 60]
        _w, _h, rows = decode_png(si.to_png(tiff(3, 2, px, compression=1, photometric=0, order='II'), 'tiff'))
        self.assertEqual(list(rows[0]) + list(rows[1]), [245, 235, 225, 215, 205, 195])

    def test_one_bit(self):
        px = [1, 0, 1, 0, 0, 0, 0, 0, 1, 1]
        _w, _h, rows = decode_png(si.to_png(tiff(10, 1, px, bits=1, compression=1), 'tiff'))
        self.assertEqual(list(rows[0]), [255, 0, 255, 0, 0, 0, 0, 0, 255, 255])

    def test_what_it_cannot_read_is_refused(self):
        with self.assertRaises(ValueError):
            si.to_png(b'BM....', 'bmp')
        with self.assertRaises(ValueError):
            si.to_png(b'not a tiff at all', 'tiff')


if __name__ == '__main__':
    unittest.main(verbosity=1)
