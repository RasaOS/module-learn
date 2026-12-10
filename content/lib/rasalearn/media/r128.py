"""EBU R128 / ITU-R BS.1770-4 loudness and true peak, pure Python standard library.

An instrument for the media profile (PLAN §22.2, B-12): it decodes nothing and
shares nothing with libavcodec. Input is PCM as one array('d') per channel.

Anchors (BS.1770-4 §1): a 997 Hz sine at 0 dBFS in one channel reads -3.01
LKFS. The same tone in both channels of a stereo signal reads 0.00. These are
the analytic truths the tests use, together with the 48 kHz coefficient table
published in the standard.

K-weighting coefficients are recomputed for any sample rate from the analog
prototype (the method libebur128 uses), so 44.1 kHz input needs no resampling.
"""

import json
import math
import sys
from array import array
from operator import mul

ABSOLUTE_GATE_LUFS = -70.0
RELATIVE_GATE_LU = 10.0
BLOCK_S = 0.400
STEP_S = 0.100
OFFSET_DB = -0.691
TRUE_PEAK_OVERSAMPLE = 4
_INTERP_HALF_TAPS = 6      # 12 taps per phase, 48 in all, the length BS.1770-4 Annex 2 uses


def k_weight_coeffs(fs):
    """(shelf, highpass), each (b0, b1, b2, a1, a2) with a0 = 1, for sample rate fs."""
    f0, g, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = math.tan(math.pi * f0 / fs)
    vh = 10.0 ** (g / 20.0)
    vb = vh ** 0.4996667741545416
    a0 = 1.0 + k / q + k * k
    shelf = ((vh + vb * k / q + k * k) / a0,
             2.0 * (k * k - vh) / a0,
             (vh - vb * k / q + k * k) / a0,
             2.0 * (k * k - 1.0) / a0,
             (1.0 - k / q + k * k) / a0)
    f0, q = 38.13547087602444, 0.5003270373238773
    k = math.tan(math.pi * f0 / fs)
    a0 = 1.0 + k / q + k * k
    highpass = (1.0, -2.0, 1.0,
                2.0 * (k * k - 1.0) / a0,
                (1.0 - k / q + k * k) / a0)
    return shelf, highpass


def biquad(x, c):
    b0, b1, b2, a1, a2 = c
    y = array("d", bytes(8 * len(x)))
    x1 = x2 = y1 = y2 = 0.0
    for i, xi in enumerate(x):
        yi = b0 * xi + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        y[i] = yi
        x2, x1, y2, y1 = x1, xi, y1, yi
    return y


def channel_weights(n):
    """BS.1770-4 channel weights by channel count (L R C Ls Rs, LFE excluded)."""
    if n == 1:
        return [1.0]
    if n == 2:
        return [1.0, 1.0]
    if n == 5:
        return [1.0, 1.0, 1.0, 1.41, 1.41]
    if n == 6:
        return [1.0, 1.0, 1.0, 0.0, 1.41, 1.41]
    raise ValueError("no default channel weights for %d channels: pass weights=" % n)


def block_powers(channels, fs, weights=None):
    """Weighted mean-square K-weighted power of each 400 ms block at a 100 ms hop."""
    weights = weights or channel_weights(len(channels))
    n = len(channels[0])
    blk = int(round(BLOCK_S * fs))
    hop = int(round(STEP_S * fs))
    if n < blk:
        return []
    nblocks = (n - blk) // hop + 1
    total = [0.0] * nblocks
    shelf, highpass = k_weight_coeffs(fs)
    for ch, g in zip(channels, weights):
        if g == 0.0:
            continue
        if len(ch) != n:
            raise ValueError("channels differ in length")
        y = biquad(biquad(ch, shelf), highpass)
        pre = array("d", bytes(8 * (n + 1)))
        acc = 0.0
        for i, v in enumerate(y):
            acc += v * v
            pre[i + 1] = acc
        for j in range(nblocks):
            s = j * hop
            total[j] += g * (pre[s + blk] - pre[s]) / blk
    return total


def power_to_lufs(p):
    return OFFSET_DB + 10.0 * math.log10(p) if p > 0.0 else float("-inf")


def integrated_loudness(channels, fs, weights=None):
    """Gated integrated loudness in LUFS, -inf when nothing passes the gates."""
    powers = block_powers(channels, fs, weights)
    above_abs = [p for p in powers if power_to_lufs(p) > ABSOLUTE_GATE_LUFS]
    if not above_abs:
        return float("-inf")
    rel_gate = power_to_lufs(sum(above_abs) / len(above_abs)) - RELATIVE_GATE_LU
    gated = [p for p in above_abs if power_to_lufs(p) > rel_gate]
    if not gated:
        return float("-inf")
    return power_to_lufs(sum(gated) / len(gated))


def sample_peak(channels):
    peak = 0.0
    for ch in channels:
        if len(ch):
            m = max(max(ch), -min(ch))
            if m > peak:
                peak = m
    return peak


def _interp_taps(half=_INTERP_HALF_TAPS, factor=TRUE_PEAK_OVERSAMPLE):
    """Polyphase windowed-sinc taps for phases 1..factor-1 as tuples. Phase 0 is the identity."""
    span = factor * half + factor
    def h(m):
        if abs(m) > span:
            return 0.0
        s = 1.0 if m == 0 else math.sin(math.pi * m / factor) / (math.pi * m / factor)
        w = 0.42 + 0.5 * math.cos(math.pi * m / span) + 0.08 * math.cos(2.0 * math.pi * m / span)
        return s * w
    phases = []
    for p in range(1, factor):
        taps = [h(factor * (half - k) + p) for k in range(2 * half)]
        norm = sum(taps)
        phases.append(tuple(t / norm for t in taps))
    l1 = max(sum(abs(t) for t in taps) for taps in phases)
    return phases, l1


_CHUNK = 256


def true_peak(channels, fs=None):
    """Linear true peak with 4x oversampling (BS.1770-4 Annex 2 method, 12 taps per phase).

    Phase 0 of the interpolator is the identity, so the result is never below the
    sample peak. A chunk, or a window, whose samples cannot beat the current peak
    under the L1 bound of the taps is skipped. That bound is exact, so skipping
    changes speed only, never the result.
    """
    phases, l1 = _interp_taps()
    half = _INTERP_HALF_TAPS
    width = 2 * half
    peak = sample_peak(channels)
    for ch in channels:
        n = len(ch)
        xp = [0.0] * half + list(ch) + [0.0] * half
        for c0 in range(0, n, _CHUNK):
            c1 = min(n, c0 + _CHUNK)
            region = xp[c0:c1 + width]
            if l1 * max(max(region), -min(region)) <= peak:
                continue
            for i in range(c0, c1):
                win = xp[i:i + width]
                if l1 * max(max(win), -min(win)) <= peak:
                    continue
                for taps in phases:
                    v = sum(map(mul, taps, win))
                    if v > peak:
                        peak = v
                    elif -v > peak:
                        peak = -v
    return peak


def to_db(linear):
    return 20.0 * math.log10(linear) if linear > 0.0 else float("-inf")


def measure(channels, fs, weights=None):
    """Everything the media profile records for a PCM signal."""
    return {
        "sample_rate": fs,
        "channels": len(channels),
        "duration_s": len(channels[0]) / float(fs) if channels else 0.0,
        "integrated_lufs": integrated_loudness(channels, fs, weights),
        "sample_peak_dbfs": to_db(sample_peak(channels)),
        "true_peak_dbtp": to_db(true_peak(channels, fs)),
    }


def main(argv=None):
    from rasalearn.media.wav import read_wav
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python3 -m rasalearn.media.r128 <file.wav>", file=sys.stderr)
        return 2
    fs, channels = read_wav(argv[0])
    res = measure(channels, fs)
    print(json.dumps({k: (round(v, 3) if isinstance(v, float) and math.isfinite(v) else v)
                      for k, v in res.items()}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
