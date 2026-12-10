"""Synthetic signals with analytic ground truth, for validating instruments.

Nothing here touches ffmpeg or any decoder: the truth comes from the maths of
the signal, which is the point (bench/README.md: score, don't eyeball).
"""

import math
from array import array

ANCHOR_HZ = 997.0
SINE_LKFS_AT_0DBFS_ONE_CHANNEL = -3.0103    # BS.1770-4 §1


def sine(fs, seconds, freq=ANCHOR_HZ, dbfs=-23.0, channels=2, phase=0.0):
    """The same sine in every channel. Returns a list of array('d')."""
    amp = 10.0 ** (dbfs / 20.0)
    n = int(round(seconds * fs))
    w = 2.0 * math.pi * freq / fs
    one = array("d", (amp * math.sin(w * i + phase) for i in range(n)))
    return [array("d", one) for _ in range(channels)]


def silence(fs, seconds, channels=2):
    n = int(round(seconds * fs))
    return [array("d", bytes(8 * n)) for _ in range(channels)]


def concat(*parts):
    """Concatenate signals with the same channel count."""
    nch = len(parts[0])
    out = []
    for c in range(nch):
        ch = array("d")
        for p in parts:
            ch.extend(p[c])
        out.append(ch)
    return out


def expected_sine_lufs(dbfs, channels):
    """Integrated loudness of a 997 Hz sine at `dbfs` present in `channels` unity-weighted channels."""
    return dbfs + SINE_LKFS_AT_0DBFS_ONE_CHANNEL + 10.0 * math.log10(channels)
