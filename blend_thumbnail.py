"""Read the preview that Blender saves near the start of a .blend file."""

import gzip
import io
import struct
import zlib
from contextlib import nullcontext

from PIL import Image
import zstandard


def _preview(stream):
    header = stream.read(8)
    if not header.startswith(b"BLENDER") or len(header) != 8:
        return None

    if header[7:] == b"1":
        suffix = stream.read(9)
        if not (len(suffix) == 9 and suffix.startswith(b"7-01v") and suffix[5:].isdigit()):
            return None
        byte_order = "<"
        block = struct.Struct("<4s12xq8x")
    else:
        suffix = stream.read(4)
        pointer = header[7:]
        if len(suffix) != 4 or pointer not in (b"_", b"-") or suffix[:1] not in (b"v", b"V"):
            return None
        if not suffix[1:].isdigit() or int(suffix[1:]) < 250:
            return None
        byte_order = "<" if suffix[:1] == b"v" else ">"
        block = struct.Struct(byte_order + ("4si12x" if pointer == b"_" else "4si16x"))

    # Only render-info blocks may precede TEST. Bound the scan and the image
    # allocation so a malformed file cannot force us to read its entire scene.
    remaining = 1024 * 1024
    while remaining >= block.size:
        data = stream.read(block.size)
        if len(data) != block.size:
            return None
        kind, length = block.unpack(data)
        if kind == b"TEST":
            if length < 8:
                return None
            shape = stream.read(8)
            if len(shape) != 8:
                return None
            width, height = struct.unpack(byte_order + "ii", shape)
            if not (0 < width <= 2048 and 0 < height <= 2048 and length == 8 + width * height * 4):
                return None
            pixels = stream.read(length - 8)
            if len(pixels) != length - 8:
                return None
            image = Image.frombytes("RGBA", (width, height), pixels, "raw", "RGBA", 0, -1)
            image.thumbnail((512, 512), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            image.save(output, "PNG")
            return output.getvalue()
        remaining -= block.size
        if kind != b"REND" or not 0 <= length <= remaining or len(stream.read(length)) != length:
            return None
        remaining -= length
    return None


def blend_thumbnail(path):
    try:
        with path.open("rb") as file:
            magic = file.read(4)
            file.seek(0)
            if magic == b"\x28\xb5\x2f\xfd":
                decoded = zstandard.ZstdDecompressor(max_window_size=64 * 1024 * 1024)
                reader = decoded.stream_reader(file, read_across_frames=True)
            elif magic.startswith(b"\x1f\x8b"):
                reader = gzip.GzipFile(fileobj=file)
            else:
                reader = nullcontext(file)
            with reader as stream:
                return _preview(stream)
    except (EOFError, gzip.BadGzipFile, zlib.error, zstandard.ZstdError, ValueError):
        return None
