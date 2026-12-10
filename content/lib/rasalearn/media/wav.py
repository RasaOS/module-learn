"""Minimal RIFF/WAVE reader and writer, pure Python standard library.

Reads PCM 8/16/24/32-bit integer and 32/64-bit IEEE float, plain or
WAVE_FORMAT_EXTENSIBLE. Returns one array('d') per channel, scaled to [-1, 1].
Shares no code with libavformat/libavcodec (B-12). Every read is size-capped.
"""

import struct
import sys
from array import array

DEFAULT_MAX_BYTES = 64 * 1024 * 1024
_PCM, _FLOAT, _EXTENSIBLE = 1, 3, 0xFFFE


class WavError(ValueError):
    pass


def read_wav(path, max_bytes=DEFAULT_MAX_BYTES):
    """Return (sample_rate, channels) where channels is a list of array('d')."""
    with open(path, "rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise WavError("not a RIFF/WAVE file")
        fmt = None
        data = None
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            cid = hdr[:4]
            size = struct.unpack("<I", hdr[4:])[0]
            if cid == b"fmt ":
                if size < 16:
                    raise WavError("fmt chunk too short")
                body = f.read(size)
                if len(body) < 16:
                    raise WavError("truncated fmt chunk")
                tag, nch, rate, _brate, _align, bits = struct.unpack("<HHIIHH", body[:16])
                if tag == _EXTENSIBLE:
                    if len(body) < 26:
                        raise WavError("truncated WAVE_FORMAT_EXTENSIBLE")
                    tag = struct.unpack("<H", body[24:26])[0]
                fmt = (tag, nch, rate, bits)
            elif cid == b"data":
                if size > max_bytes:
                    raise WavError("data chunk of %d bytes exceeds the %d byte cap" % (size, max_bytes))
                data = f.read(size)   # a streamed WAV may claim 0xFFFFFFFF: we read what exists, under the cap
                if size == 0xFFFFFFFF and len(data) > max_bytes:
                    raise WavError("data exceeds the %d byte cap" % max_bytes)
            else:
                f.seek(size, 1)
            if size % 2 and size != 0xFFFFFFFF:
                f.seek(1, 1)
    if fmt is None or data is None:
        raise WavError("missing fmt or data chunk")
    tag, nch, rate, bits = fmt
    if nch < 1 or nch > 16 or rate < 1000 or rate > 768000:
        raise WavError("implausible channel count or sample rate")
    frame = nch * bits // 8
    if frame == 0 or bits % 8:
        raise WavError("unsupported bit depth %d" % bits)
    data = data[: len(data) - len(data) % frame]
    if tag == _PCM and bits == 8:
        raw = array("B", data)
        scale = 1.0 / 128.0
        samples = array("d", ((v - 128) * scale for v in raw))
    elif tag == _PCM and bits == 16:
        raw = array("h", data)
        samples = _scaled(raw, 1.0 / 32768.0)
    elif tag == _PCM and bits == 24:
        n = len(data) // 3
        wide = bytearray(4 * n)
        wide[1::4] = data[0::3]
        wide[2::4] = data[1::3]
        wide[3::4] = data[2::3]
        raw = array("i", bytes(wide))
        samples = _scaled(raw, 1.0 / 2147483648.0)
    elif tag == _PCM and bits == 32:
        raw = array("i", data)
        samples = _scaled(raw, 1.0 / 2147483648.0)
    elif tag == _FLOAT and bits == 32:
        raw = array("f", data)
        samples = _scaled(raw, 1.0)
    elif tag == _FLOAT and bits == 64:
        raw = array("d", data)
        samples = _scaled(raw, 1.0)
    else:
        raise WavError("unsupported format tag %d at %d bits" % (tag, bits))
    channels = [array("d", samples[c::nch]) for c in range(nch)]
    return rate, channels


def _scaled(raw, scale):
    if sys.byteorder == "big":
        raw.byteswap()
    if scale == 1.0:
        return array("d", raw)
    return array("d", (v * scale for v in raw))


def write_wav(path, rate, channels, fmt="s16"):
    """Write channels (sequences of floats in [-1, 1]) as PCM s16 or IEEE float f32."""
    nch = len(channels)
    n = len(channels[0])
    if any(len(c) != n for c in channels):
        raise WavError("channels differ in length")
    if fmt == "s16":
        tag, bits, code = _PCM, 16, "h"
        inter = array("h", bytes(2 * n * nch))
        for c, ch in enumerate(channels):
            inter[c::nch] = array("h", (int(round(max(-1.0, min(1.0, v)) * 32767.0)) for v in ch))
    elif fmt == "f32":
        tag, bits, code = _FLOAT, 32, "f"
        inter = array("f", bytes(4 * n * nch))
        for c, ch in enumerate(channels):
            inter[c::nch] = array("f", ch)
    else:
        raise WavError("fmt must be s16 or f32")
    if sys.byteorder == "big":
        inter.byteswap()
    body = inter.tobytes()
    block = nch * bits // 8
    fmt_chunk = struct.pack("<HHIIHH", tag, nch, rate, rate * block, block, bits)
    out = b"".join([
        b"RIFF", struct.pack("<I", 4 + 8 + len(fmt_chunk) + 8 + len(body)), b"WAVE",
        b"fmt ", struct.pack("<I", len(fmt_chunk)), fmt_chunk,
        b"data", struct.pack("<I", len(body)), body,
    ])
    with open(path, "wb") as f:
        f.write(out)
    return len(out)
