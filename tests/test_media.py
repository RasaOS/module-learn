"""Tests for the media instrument layer (PLAN §22.2, B-12): pure-stdlib WAV and EBU R128.

Ground truth is analytic (BS.1770-4 anchors and the published 48 kHz coefficient
table), never a decoder. When ffmpeg is on PATH its own ebur128 filter is used as a
second, decoder-independent instrument that must agree.
"""

import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "content", "lib"))

from rasalearn.media import fixtures, r128  # noqa: E402
from rasalearn.media.wav import WavError, read_wav, write_wav  # noqa: E402

FS = 48000


class KWeighting(unittest.TestCase):
    def test_48k_coefficients_match_the_bs1770_table(self):
        shelf, highpass = r128.k_weight_coeffs(48000)
        for got, want in zip(shelf, (1.53512485958697, -2.69169618940638, 1.19839281085285,
                                     -1.69065929318241, 0.73248077421585)):
            self.assertAlmostEqual(got, want, places=11)
        for got, want in zip(highpass, (1.0, -2.0, 1.0, -1.99004745483398, 0.99007225036621)):
            self.assertAlmostEqual(got, want, places=11)

    def test_other_rates_get_recomputed_coefficients(self):
        self.assertNotAlmostEqual(r128.k_weight_coeffs(44100)[0][0], r128.k_weight_coeffs(48000)[0][0], places=3)


class Loudness(unittest.TestCase):
    def test_anchor_mono_0dbfs_reads_minus_3_01(self):
        sig = fixtures.sine(FS, 1.5, dbfs=0.0, channels=1)
        self.assertAlmostEqual(r128.integrated_loudness(sig, FS), -3.01, delta=0.01)

    def test_stereo_minus_23_reads_minus_23(self):
        sig = fixtures.sine(FS, 1.5, dbfs=-23.0, channels=2)
        self.assertAlmostEqual(r128.integrated_loudness(sig, FS), -23.0, delta=0.01)

    def test_channel_summation_adds_3_01(self):
        mono = r128.integrated_loudness(fixtures.sine(FS, 1.5, dbfs=-23.0, channels=1), FS)
        stereo = r128.integrated_loudness(fixtures.sine(FS, 1.5, dbfs=-23.0, channels=2), FS)
        self.assertAlmostEqual(stereo - mono, 3.01, delta=0.02)
        self.assertAlmostEqual(mono, fixtures.expected_sine_lufs(-23.0, 1), delta=0.01)

    def test_sample_rate_independence(self):
        a = r128.integrated_loudness(fixtures.sine(48000, 1.5, dbfs=-23.0), 48000)
        b = r128.integrated_loudness(fixtures.sine(44100, 1.5, dbfs=-23.0), 44100)
        self.assertAlmostEqual(a, b, delta=0.02)

    def test_silence_and_too_short_are_minus_inf(self):
        self.assertEqual(r128.integrated_loudness(fixtures.silence(FS, 1.0), FS), float("-inf"))
        self.assertEqual(r128.integrated_loudness(fixtures.sine(FS, 0.3), FS), float("-inf"))

    def test_absolute_gate(self):
        sig = fixtures.sine(FS, 1.0, dbfs=-80.0, channels=1)   # -83 LUFS, below the -70 gate
        self.assertEqual(r128.integrated_loudness(sig, FS), float("-inf"))

    def test_relative_gate_drops_a_quiet_tail(self):
        loud = fixtures.sine(FS, 1.0, dbfs=-20.0, channels=1)
        quiet = fixtures.sine(FS, 3.0, dbfs=-60.0, channels=1)   # above the absolute gate, 40 LU down
        sig = fixtures.concat(loud, quiet)
        powers = r128.block_powers(sig, FS)
        ungated = r128.power_to_lufs(sum(powers) / len(powers))
        gated = r128.integrated_loudness(sig, FS)
        loud_level = fixtures.expected_sine_lufs(-20.0, 1)
        self.assertLess(ungated, loud_level - 5.0)
        self.assertGreater(gated, loud_level - 1.0)    # straddling blocks pull it down a little
        self.assertLess(gated, loud_level + 0.05)

    def test_unknown_layout_needs_explicit_weights(self):
        with self.assertRaises(ValueError):
            r128.channel_weights(3)


class Peaks(unittest.TestCase):
    def test_true_peak_is_never_below_sample_peak(self):
        sig = fixtures.sine(FS, 0.5, freq=997.0, dbfs=-6.0, channels=1)
        self.assertGreaterEqual(r128.true_peak(sig), r128.sample_peak(sig))
        self.assertAlmostEqual(r128.to_db(r128.true_peak(sig)), -6.0, delta=0.02)

    def test_intersample_peak_the_sample_peak_misses(self):
        # 12 kHz sampled at 48 kHz with a quarter-period phase offset: every sample sits
        # 3.01 dB below the crest. 4x oversampling must recover the crest.
        sig = fixtures.sine(FS, 0.5, freq=12000.0, dbfs=-6.0, channels=1, phase=math.pi / 4)
        self.assertAlmostEqual(r128.to_db(r128.sample_peak(sig)), -9.01, delta=0.05)
        self.assertAlmostEqual(r128.to_db(r128.true_peak(sig)), -6.0, delta=0.25)

    def test_measure_reports_everything(self):
        res = r128.measure(fixtures.sine(FS, 0.5, dbfs=-20.0, channels=2), FS)
        self.assertEqual(res["channels"], 2)
        self.assertAlmostEqual(res["duration_s"], 0.5)
        self.assertAlmostEqual(res["integrated_lufs"], -20.0, delta=0.02)
        self.assertAlmostEqual(res["sample_peak_dbfs"], -20.0, delta=0.01)
        self.assertAlmostEqual(res["true_peak_dbtp"], -20.0, delta=0.02)


class Wav(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rasa-media-")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_roundtrip_s16_and_f32(self):
        sig = fixtures.sine(FS, 0.1, dbfs=-6.0, channels=2, phase=0.7)
        for fmt, tol in (("s16", 1.0 / 32767 + 1e-9), ("f32", 1e-6)):
            path = os.path.join(self.dir, "t." + fmt + ".wav")
            write_wav(path, FS, sig, fmt=fmt)
            rate, back = read_wav(path)
            self.assertEqual(rate, FS)
            self.assertEqual(len(back), 2)
            self.assertEqual(len(back[0]), len(sig[0]))
            self.assertLessEqual(max(abs(a - b) for a, b in zip(sig[1], back[1])), tol)

    def _handmade(self, tag, bits, nch, payload, extensible=False):
        block = nch * bits // 8
        if extensible:
            fmt = struct.pack("<HHIIHH", 0xFFFE, nch, FS, FS * block, block, bits)
            fmt += struct.pack("<HHI", 22, bits, 0) + struct.pack("<H", tag) + b"\x00\x00" + b"\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"
        else:
            fmt = struct.pack("<HHIIHH", tag, nch, FS, FS * block, block, bits)
        junk = b"LIST" + struct.pack("<I", 5) + b"abcde" + b"\x00"   # odd-sized chunk plus pad byte
        body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + junk + b"data" + struct.pack("<I", len(payload)) + payload
        path = os.path.join(self.dir, "h.wav")
        with open(path, "wb") as f:
            f.write(b"RIFF" + struct.pack("<I", len(body)) + body)
        return path

    def test_24bit_pcm(self):
        payload = b"".join(struct.pack("<i", v)[:3] for v in (0x7FFFFF, -0x800000, 0, 0x400000))
        rate, ch = read_wav(self._handmade(1, 24, 1, payload))
        self.assertAlmostEqual(ch[0][0], 1.0, places=5)
        self.assertAlmostEqual(ch[0][1], -1.0, places=9)
        self.assertEqual(ch[0][2], 0.0)
        self.assertAlmostEqual(ch[0][3], 0.5, places=9)

    def test_extensible_float_multichannel(self):
        frames = [(0.25, -0.5, 1.0), (0.0, 0.125, -1.0)]
        payload = b"".join(struct.pack("<3f", *fr) for fr in frames)
        rate, ch = read_wav(self._handmade(3, 32, 3, payload, extensible=True))
        self.assertEqual(len(ch), 3)
        self.assertEqual(list(ch[1]), [-0.5, 0.125])
        self.assertEqual(list(ch[2]), [1.0, -1.0])

    def test_rejects_garbage_and_oversize(self):
        bad = os.path.join(self.dir, "bad.wav")
        with open(bad, "wb") as f:
            f.write(b"not a wav file at all, just bytes")
        with self.assertRaises(WavError):
            read_wav(bad)
        big = os.path.join(self.dir, "big.wav")
        write_wav(big, FS, fixtures.sine(FS, 0.2, channels=1))
        with self.assertRaises(WavError):
            read_wav(big, max_bytes=1000)
        with self.assertRaises(WavError):
            read_wav(self._handmade(1, 12, 1, b"\x00" * 6))   # 12-bit: unsupported


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not on PATH: second-instrument check skipped")
class FfmpegAgrees(unittest.TestCase):
    """ffmpeg's ebur128 is the second instrument (B-12): it shares nothing with this code."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rasa-media-ff-")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ffmpeg(self, path):
        cmd = [shutil.which("ffmpeg"), "-nostats", "-hide_banner", "-nostdin", "-i", path,
               "-af", "ebur128=peak=true", "-f", "null", "-"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            self.skipTest("ffmpeg did not run: %s" % e)
        if proc.returncode != 0:
            self.skipTest("ffmpeg failed: %s" % proc.stderr[-300:])
        # Per-frame progress lines also carry "I:" (the first reads -70.0), so parse the summary only.
        summary = proc.stderr[proc.stderr.rfind("Summary:"):]
        m_i = re.search(r"I:\s+(-?[\d.]+) LUFS", summary)
        m_p = re.search(r"True peak:\s+Peak:\s+(-?[\d.]+) dBFS", summary)
        if not (m_i and m_p):
            self.skipTest("could not parse ffmpeg's ebur128 summary")
        return float(m_i.group(1)), float(m_p.group(1))

    def test_steady_stereo_tone(self):
        sig = fixtures.sine(FS, 1.0, dbfs=-23.0, channels=2)
        path = os.path.join(self.dir, "tone.wav")
        write_wav(path, FS, sig, fmt="f32")
        rate, back = read_wav(path)
        ours = r128.measure(back, rate)
        ff_i, ff_tp = self._ffmpeg(path)
        self.assertAlmostEqual(ours["integrated_lufs"], ff_i, delta=0.1)   # ffmpeg prints one decimal
        self.assertAlmostEqual(ours["true_peak_dbtp"], ff_tp, delta=0.2)

    def test_gated_mono_signal(self):
        sig = fixtures.concat(fixtures.sine(FS, 1.0, dbfs=-20.0, channels=1),
                              fixtures.sine(FS, 2.0, dbfs=-60.0, channels=1))
        path = os.path.join(self.dir, "gated.wav")
        write_wav(path, FS, sig, fmt="s16")
        rate, back = read_wav(path)
        ours = r128.integrated_loudness(back, rate)
        ff_i, _ = self._ffmpeg(path)
        self.assertAlmostEqual(ours, ff_i, delta=0.3)   # block alignment at the loud/quiet edge


if __name__ == "__main__":
    unittest.main()
