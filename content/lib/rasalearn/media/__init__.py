"""Instrument layer of the media profile (PLAN §22.2, B-12).

Instruments measure what a media target produced. B-12 requires them to be
independent of the target at the decoder level, so nothing here decodes a
compressed format: every parser is pure Python standard library over
uncompressed containers (WAV today, PPM/PNG/y4m next). When the target is
ffmpeg, ffprobe is *not* an instrument (same libavcodec); at most it is the
second of two instruments that must agree.

Modules:
  wav       RIFF/WAVE reader and writer (PCM 8/16/24/32, float 32/64, EXTENSIBLE)
  r128      EBU R128 / ITU-R BS.1770-4: K-weighting, gating, integrated loudness,
            sample peak, 4x oversampled true peak
  fixtures  synthetic signals with analytic ground truth for validating instruments
"""
