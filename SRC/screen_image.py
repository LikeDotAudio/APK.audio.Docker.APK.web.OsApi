# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""🖼️ An instrument's screen dump as a PNG a browser can show — standard library only.

The 54641D answers `:DISPlay:DATA? TIFF, SCReen` with a baseline TIFF (measured
2026-11-04: 512×349, 8-bit BlackIsZero grey, PackBits, one strip) and no browser
but Safari draws TIFF. This reads the baseline cases a scope sends — uncompressed
or PackBits (32773), 1- or 8-bit grey, WhiteIsZero or BlackIsZero, any number of
strips, either byte order — and writes a greyscale PNG with zlib. Anything else
raises ValueError and the caller serves the original bytes.
"""

import struct
import zlib


def _packbits(data, expected):
    out = bytearray()
    i = 0
    while i < len(data) and len(out) < expected:
        n = data[i]
        i += 1
        if n < 128:                       # copy the next n+1 bytes
            out += data[i:i + n + 1]
            i += n + 1
        elif n > 128:                     # repeat the next byte 257-n times
            out += bytes([data[i]]) * (257 - n)
            i += 1
        # 128 is a no-op
    return bytes(out[:expected])


def _tags(b):
    if b[:4] not in (b'II*\x00', b'MM\x00*'):
        raise ValueError('not a TIFF')
    e = '<' if b[:2] == b'II' else '>'
    ifd = struct.unpack(e + 'I', b[4:8])[0]
    count = struct.unpack(e + 'H', b[ifd:ifd + 2])[0]
    size = {1: 1, 3: 2, 4: 4}
    fmt = {1: 'B', 3: 'H', 4: 'I'}
    tags = {}
    for i in range(count):
        at = ifd + 2 + 12 * i
        tag, typ, n = struct.unpack(e + 'HHI', b[at:at + 8])
        if typ not in size:
            continue
        span = size[typ] * n
        where = at + 8 if span <= 4 else struct.unpack(e + 'I', b[at + 8:at + 12])[0]
        tags[tag] = list(struct.unpack(e + fmt[typ] * n, b[where:where + span]))
    return tags


def tiff_to_gray(b):
    """(width, height, rows of 8-bit grey bytes) from a baseline greyscale TIFF."""
    t = _tags(b)
    width, height = t[256][0], t[257][0]
    bits = t.get(258, [1])[0]
    compression = t.get(259, [1])[0]
    photometric = t.get(262, [1])[0]
    if t.get(277, [1])[0] != 1 or bits not in (1, 8) or compression not in (1, 32773) or photometric not in (0, 1):
        raise ValueError(f'unsupported TIFF: bits {bits}, compression {compression}, photometric {photometric}')
    row_bytes = width if bits == 8 else (width + 7) // 8
    rows_per_strip = t.get(278, [height])[0]
    raw = bytearray()
    for k, (off, n) in enumerate(zip(t[273], t[279])):
        rows = min(rows_per_strip, height - k * rows_per_strip)
        chunk = b[off:off + n]
        raw += _packbits(chunk, rows * row_bytes) if compression == 32773 else chunk[:rows * row_bytes]
    if len(raw) < height * row_bytes:
        raise ValueError('TIFF strips are short')
    rows = []
    for y in range(height):
        line = raw[y * row_bytes:(y + 1) * row_bytes]
        if bits == 1:
            line = bytes(255 if (line[x >> 3] >> (7 - (x & 7))) & 1 else 0 for x in range(width))
        if photometric == 0:                      # WhiteIsZero
            line = bytes(255 - v for v in line)
        rows.append(bytes(line))
    return width, height, rows


def gray_png(width, height, rows):
    def chunk(kind, data):
        body = kind + data
        return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body) & 0xffffffff)
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0)
    idat = zlib.compress(b''.join(b'\x00' + r for r in rows), 6)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', idat) + chunk(b'IEND', b'')


def to_png(data, fmt):
    """PNG bytes for a stored screen, or ValueError when it cannot be converted."""
    if fmt == 'png':
        return data
    if fmt == 'tiff':
        return gray_png(*tiff_to_gray(data))
    raise ValueError(f'{fmt} is served as it is')
