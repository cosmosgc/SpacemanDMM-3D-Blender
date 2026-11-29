"""Minimal PNG/DMI pixel access for the Doom exporter (standard library only)."""

from __future__ import annotations

import struct
import zlib

_DIRECTION_ORDER = (2, 1, 4, 8, 6, 10, 5, 9)
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


class PngError(ValueError):
    pass


def _chunks(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise PngError("Not a PNG file")
    position = 8
    while position + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        position += 8
        body = data[position:position + length]
        position += length + 4  # CRC
        yield kind, body
        if kind == b"IEND":
            break


def _paeth(left, above, corner):
    estimate = left + above - corner
    distances = (abs(estimate - left), abs(estimate - above), abs(estimate - corner))
    return (left, above, corner)[distances.index(min(distances))]


def decode_png(data):
    """Decode a non-interlaced PNG into (width, height, RGBA bytes)."""
    width = height = depth = color = interlace = None
    palette = b""
    transparency = None
    compressed = bytearray()
    for kind, body in _chunks(data):
        if kind == b"IHDR":
            width, height, depth, color, _compression, _filter, interlace = struct.unpack(">IIBBBBB", body[:13])
        elif kind == b"PLTE":
            palette = body
        elif kind == b"tRNS":
            transparency = body
        elif kind == b"IDAT":
            compressed.extend(body)
    if width is None or height is None:
        raise PngError("PNG has no IHDR")
    if interlace != 0:
        raise PngError(f"Unsupported PNG bit depth/interlace: {depth}/{interlace}")
    channels = _CHANNELS.get(color)
    if channels is None:
        raise PngError(f"Unsupported PNG color type: {color}")
    if depth not in ((1, 2, 4, 8) if color in (0, 3) else (8,)):
        raise PngError(f"Unsupported PNG bit depth/interlace: {depth}/{interlace}")
    raw = zlib.decompress(bytes(compressed))
    stride = (width * channels * depth + 7) // 8
    filter_bpp = max(1, (channels * depth + 7) // 8)
    previous = bytearray(stride)
    rows = []
    position = 0
    for _ in range(height):
        if position >= len(raw):
            raise PngError("Truncated PNG data")
        kind = raw[position]
        position += 1
        line = bytearray(raw[position:position + stride])
        position += stride
        if kind == 1:
            for i in range(filter_bpp, stride):
                line[i] = (line[i] + line[i - filter_bpp]) & 0xFF
        elif kind == 2:
            for i in range(stride):
                line[i] = (line[i] + previous[i]) & 0xFF
        elif kind == 3:
            for i in range(stride):
                left = line[i - filter_bpp] if i >= filter_bpp else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif kind == 4:
            for i in range(stride):
                left = line[i - filter_bpp] if i >= filter_bpp else 0
                corner = previous[i - filter_bpp] if i >= filter_bpp else 0
                line[i] = (line[i] + _paeth(left, previous[i], corner)) & 0xFF
        elif kind != 0:
            raise PngError(f"Unsupported PNG filter: {kind}")
        rows.append(line)
        previous = line

    transparent_gray = transparent_rgb = None
    if transparency is not None:
        if color == 0 and len(transparency) >= 2:
            transparent_gray = struct.unpack(">H", transparency[:2])[0]
            if depth == 8:
                transparent_gray &= 0xFF
        elif color == 2 and len(transparency) >= 6:
            transparent_rgb = tuple(struct.unpack(">HHH", transparency[:6])[i] & 0xFF for i in range(3))

    output = bytearray(width * height * 4)
    for y, line in enumerate(rows):
        target = y * width * 4
        for x in range(width):
            index = target + x * 4
            if depth < 8:
                bit = x * depth
                shift = 8 - depth - (bit & 7)
                sample = (line[bit >> 3] >> shift) & ((1 << depth) - 1)
            else:
                sample = None
            if color == 0:
                gray = line[x] if depth == 8 else sample * 255 // ((1 << depth) - 1)
                raw_gray = line[x] if depth == 8 else sample
                output[index:index + 4] = bytes((gray, gray, gray,
                                                 0 if raw_gray == transparent_gray else 255))
            elif color == 2:
                red, green, blue = line[x * 3:x * 3 + 3]
                alpha = 0 if transparent_rgb == (red, green, blue) else 255
                output[index:index + 4] = bytes((red, green, blue, alpha))
            elif color == 3:
                entry = line[x] if depth == 8 else sample
                red, green, blue = palette[entry * 3:entry * 3 + 3]
                alpha = transparency[entry] if transparency is not None and entry < len(transparency) else 255
                output[index:index + 4] = bytes((red, green, blue, alpha))
            elif color == 4:
                gray, alpha = line[x * 2:x * 2 + 2]
                output[index:index + 4] = bytes((gray, gray, gray, alpha))
            else:
                output[index:index + 4] = line[x * 4:x * 4 + 4]
    return width, height, bytes(output)


def _chunk(kind, body):
    return (struct.pack(">I", len(body)) + kind + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))


def encode_png(width, height, pixels, offset=None, description=None):
    """Encode RGBA pixels. offset=(left, top) writes the ZDoom grAb sprite chunk."""
    if len(pixels) != width * height * 4:
        raise PngError("Pixel buffer does not match dimensions")
    body = bytearray()
    for y in range(height):
        body.append(0)
        body.extend(pixels[y * width * 4:(y + 1) * width * 4])
    chunks = [_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))]
    if offset is not None:
        # ZDoom reads two signed, big-endian 32-bit values (not Doom patch shorts).
        chunks.append(_chunk(b"grAb", struct.pack(">ii", int(offset[0]), int(offset[1]))))
    if description is not None:
        chunks.append(_chunk(b"tEXt", b"Description\0" + description.encode("latin-1", "replace")))
    chunks.append(_chunk(b"IDAT", zlib.compress(bytes(body), 9)))
    chunks.append(_chunk(b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


def crop_rgba(width, height, pixels, x, y, crop_width, crop_height):
    if x < 0 or y < 0 or x + crop_width > width or y + crop_height > height:
        raise PngError("Crop rectangle is outside the image")
    output = bytearray(crop_width * crop_height * 4)
    for row in range(crop_height):
        source = ((y + row) * width + x) * 4
        target = row * crop_width * 4
        output[target:target + crop_width * 4] = pixels[source:source + crop_width * 4]
    return crop_width, crop_height, bytes(output)


def frame_rect(info, state, direction=2, frame=0):
    """DMI animation frames are interleaved by direction."""
    entry = info.states.get(state)
    if entry is None:
        entry = info.states.get("")
    if entry is None:
        return None
    slot = _DIRECTION_ORDER.index(direction) if direction in _DIRECTION_ORDER else 0
    if slot >= entry.dirs:
        slot = 0
    if not 0 <= frame < entry.frames:
        raise PngError(f"Frame {frame} outside state {state!r}")
    index = entry.first_frame + frame * entry.dirs + slot
    columns = max(1, info.image_width // info.frame_width)
    return ((index % columns) * info.frame_width,
            (index // columns) * info.frame_height,
            info.frame_width, info.frame_height)


def crop_frame(width, height, pixels, info, state, direction=2, frame=0):
    rect = frame_rect(info, state, direction, frame)
    if rect is None:
        return None
    return crop_rgba(width, height, pixels, *rect)


def scale_rgba(width, height, pixels, target_width, target_height):
    if (width, height) == (target_width, target_height):
        return width, height, pixels
    output = bytearray(target_width * target_height * 4)
    for y in range(target_height):
        source_y = min(height - 1, (y * height) // target_height)
        source_row = source_y * width * 4
        target_row = y * target_width * 4
        for x in range(target_width):
            source_x = min(width - 1, (x * width) // target_width)
            source = source_row + source_x * 4
            target = target_row + x * 4
            output[target:target + 4] = pixels[source:source + 4]
    return target_width, target_height, bytes(output)


def tint_rgba(pixels, color):
    """Multiply pixels by an sRGB tint. color is (r, g, b, a) in 0..1."""
    red, green, blue, alpha = color
    if (red, green, blue, alpha) == (1.0, 1.0, 1.0, 1.0):
        return pixels
    output = bytearray(len(pixels))
    red_value, green_value, blue_value, alpha_value = (
        max(0, min(255, round(channel * 255))) for channel in (red, green, blue, alpha))
    for index in range(0, len(pixels), 4):
        output[index] = pixels[index] * red_value // 255
        output[index + 1] = pixels[index + 1] * green_value // 255
        output[index + 2] = pixels[index + 2] * blue_value // 255
        output[index + 3] = pixels[index + 3] * alpha_value // 255
    return bytes(output)


def has_partial_alpha(pixels, threshold=250):
    return any(0 < pixels[index] < threshold for index in range(3, len(pixels), 4))


def composite_rgba(base, overlay, x=0, y=0):
    """Straight-alpha source-over; coordinates are top-left pixel coordinates."""
    width, height, pixels = base
    ow, oh, source = overlay
    output = bytearray(pixels)
    for sy in range(max(0, -y), min(oh, height - y)):
        for sx in range(max(0, -x), min(ow, width - x)):
            si, di = (sy * ow + sx) * 4, ((sy + y) * width + sx + x) * 4
            sa, da = source[si + 3], output[di + 3]
            alpha = sa * 255 + da * (255 - sa)
            if not alpha:
                continue
            for channel in range(3):
                output[di + channel] = (
                    source[si + channel] * sa * 255
                    + output[di + channel] * da * (255 - sa) + alpha // 2
                ) // alpha
            output[di + 3] = (alpha + 127) // 255
    return width, height, bytes(output)
