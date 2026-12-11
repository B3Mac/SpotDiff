"""Find one clip's audio inside another clip's media.

Re-exports re-consolidate embedded media, so the same recording turns up as a
different file with different mob IDs, different handles, and sometimes a
different bit depth (a 24-bit source rounded to 16 bits in one export). The
match is therefore done on the top 16 bits of each sample, allowing a couple
of LSBs of rounding or dither:

  1. a coarse 32-sample fingerprint (value >> 6) finds candidate offsets with a
     plain bytes search, which is fast;
  2. each candidate is checked sample by sample over a few thousand samples.

When an export also resampled the audio (different sample-rate conversion in
each export), no sample-level match exists. For clips that already share a
name, a last resort compares loudness envelopes and then waveforms by
correlation, and accepts only a strong match.
"""
from __future__ import annotations

import math
import struct
import sys
from array import array
from fractions import Fraction
from typing import Dict, Optional, Tuple

from .load import Loaded
from .media import AudioSource, _pick_channel

PROBE = 4096                 # samples compared when verifying an offset
WINDOW = 32                  # samples in a coarse fingerprint
COARSE_SHIFT = 6             # fingerprint resolution: 16-bit >> 6
TOLERANCE = 2                # LSBs (16-bit) of rounding/dither allowed
MAX_SEARCH_SECONDS = 15 * 60
LITTLE = sys.byteorder == "little"


def _mono(src: AudioSource, start: int, count: int, channel: int) -> bytes:
    data = src.read(start, count)
    if src.channels > 1:
        data = _pick_channel(data, src.channels, src.width, min(max(channel, 1), src.channels))
    return data


def _top16(src: AudioSource, start: int, count: int, channel: int) -> Optional[array]:
    """Samples as signed 16-bit values (the top 16 bits of whatever was stored)."""
    data = _mono(src, start, count, channel)
    w = src.width
    if not data:
        return array("h")
    if src.is_float:
        if w != 4:
            return None
        f = array("f", data)
        if src.big_endian == LITTLE:
            f.byteswap()
        return array("h", (max(-32768, min(32767, int(x * 32767))) for x in f))
    mv = memoryview(data)
    n = len(data) // w
    out = bytearray(n * 2)
    if src.big_endian:
        hi, lo = mv[0::w][:n], (mv[1::w][:n] if w > 1 else bytes(n))
    else:
        hi, lo = mv[w - 1::w][:n], (mv[w - 2::w][:n] if w > 1 else bytes(n))
    if w == 1:  # 8-bit WAV is unsigned
        hi = bytes((b ^ 0x80) for b in hi)
    if LITTLE:
        out[0::2], out[1::2] = lo, hi
    else:
        out[0::2], out[1::2] = hi, lo
    return array("h", bytes(out))


def _coarse(a) -> bytes:
    return array("h", [v >> COARSE_SHIFT for v in a]).tobytes()


def _lively(a) -> bool:
    """Silence and near-silence can't be placed; need varied coarse values."""
    return len({v >> COARSE_SHIFT for v in a}) >= 8


def _close(a, b) -> bool:
    if len(a) != len(b) or not a:
        return False
    for x, y in zip(a, b):
        if x - y > TOLERANCE or y - x > TOLERANCE:
            return False
    return True


ENV_BLOCK = 64               # samples per envelope point (1.3 ms at 48k)
ENV_PROBE = 512              # envelope points compared (~0.7 s)
MIN_ENV_CORR = 0.95
MIN_WAVE_CORR = 0.90


def _envelope(a, start: int = 0, count: Optional[int] = None) -> list:
    end = len(a) if count is None else min(len(a), start + count * ENV_BLOCK)
    return [sum(map(abs, a[i:i + ENV_BLOCK])) for i in range(start, end - ENV_BLOCK + 1, ENV_BLOCK)]


def _ncc(x, y) -> float:
    n = min(len(x), len(y))
    if n < 8:
        return 0.0
    mx = sum(x[:n]) / n
    my = sum(y[:n]) / n
    sxy = sxx = syy = 0.0
    for a, b in zip(x[:n], y[:n]):
        a -= mx
        b -= my
        sxy += a * b
        sxx += a * a
        syy += b * b
    return sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else 0.0


class Aligner:
    def __init__(self, old: Loaded, new: Loaded):
        self.old = old
        self.new = new
        self._hay: Dict[Tuple[str, int], Optional[Tuple[array, bytes]]] = {}
        self._delta: Dict[Tuple, Optional[int]] = {}

    @staticmethod
    def _key(media, channel) -> Tuple[str, int]:
        return (media.kind + "|" + media.path + "|" + media.key + "|" + media.name, channel)

    def _haystack(self, o) -> Optional[Tuple[array, bytes]]:
        k = self._key(o.media, o.channel)
        if k not in self._hay:
            src = self.old.source_for(o.media)
            if src is None or src.frames > MAX_SEARCH_SECONDS * src.sample_rate:
                self._hay[k] = None
            else:
                s16 = _top16(src, 0, src.frames, o.channel)
                self._hay[k] = (s16, _coarse(s16)) if s16 is not None else None
        return self._hay[k]

    def _media_delta(self, n, o) -> Optional[int]:
        """Frames to add to a position in n's media to land on the same sample in o's media."""
        key = self._key(n.media, n.channel) + self._key(o.media, o.channel)
        if key in self._delta:
            return self._delta[key]
        self._delta[key] = None
        sn, so = self.new.source_for(n.media), self.old.source_for(o.media)
        if sn is None or so is None or sn.sample_rate != so.sample_rate:
            return None
        hay = self._haystack(o)
        if not hay:
            return None
        h16, hc = hay
        start = int(round(n.media_in * sn.sample_rate))
        length = max(1, int(round(n.length * sn.sample_rate)))
        for frac in (0.1, 0.3, 0.5, 0.7, 0.9, 0.0):
            at = start + int(length * frac)
            p16 = _top16(sn, at, min(PROBE, max(0, sn.frames - at)), n.channel)
            if p16 is None or len(p16) < 512:
                continue
            tried = 0
            for k in range(0, len(p16) - WINDOW, 384):
                win = p16[k:k + WINDOW]
                if not _lively(win):
                    continue
                tried += 1
                needle = _coarse(win)
                idx = hc.find(needle)
                tries = 0
                while idx >= 0 and tries < 64:
                    tries += 1
                    if idx % 2 == 0:
                        cand = idx // 2 - k  # where p16[0] sits in o's media
                        if cand >= 0 and _close(p16, h16[cand:cand + len(p16)]):
                            self._delta[key] = cand - at
                            return self._delta[key]
                    idx = hc.find(needle, idx + 1)
                if tried >= 3:  # a rounding flip can spoil one window, rarely three
                    break
        return None

    def _fuzzy_delta(self, n, o) -> Optional[int]:
        """Same sound, not the same samples: envelope correlation to find the
        offset, waveform correlation to pin it to the sample."""
        key = ("fuzzy",) + self._key(n.media, n.channel) + self._key(o.media, o.channel)
        if key in self._delta:
            return self._delta[key]
        self._delta[key] = None
        sn = self.new.source_for(n.media)
        hay = self._haystack(o)
        if sn is None or not hay:
            return None
        h16 = hay[0]
        if self.old.source_for(o.media).sample_rate != sn.sample_rate:
            return None
        start = int(round(n.media_in * sn.sample_rate))
        length = int(round(n.length * sn.sample_rate))
        span = min(length, ENV_PROBE * ENV_BLOCK)
        at = start + max(0, (length - span) // 2)
        p16 = _top16(sn, at, span, n.channel)
        if p16 is None or len(p16) < 16 * ENV_BLOCK:
            return None
        pe = _envelope(p16)
        if max(pe) < 32 * ENV_BLOCK:  # too quiet to place
            return None
        w = p16[:min(len(p16), 4096)]

        def refine(center: int, reach: int):
            top = (0.0, None)
            for off in range(max(0, center - reach), min(len(h16) - len(w), center + reach) + 1):
                c = _ncc(w[::2], h16[off:off + len(w):2])
                if c > top[0]:
                    top = (c, off)
            return top

        # most re-exports keep the clip where it was in its source: check that spot first
        expect = int(round(o.media_in * sn.sample_rate)) + (at - start)
        if 0 <= expect <= len(h16) - len(w) and _ncc(w[::2], h16[expect:expect + len(w):2]) >= MIN_WAVE_CORR:
            c, off = refine(expect, 8)
            if off is not None and c >= MIN_WAVE_CORR:
                self._delta[key] = off - at
                return self._delta[key]
        he = _envelope(h16)
        lags = range(0, max(0, len(he) - len(pe)) + 1)
        # most re-exports keep the clip where it was in its source: try that first
        guess = (int(round(o.media_in * sn.sample_rate)) + (at - start)) // ENV_BLOCK
        order = sorted(lags, key=lambda L: abs(L - guess))[:3000]
        best = (0.0, None)
        for L in order:
            c = _ncc(pe, he[L:L + len(pe)])
            if c > best[0]:
                best = (c, L)
                if c > 0.995:
                    break
        if best[1] is None or best[0] < 0.75:  # coarse: envelope phase is only block-accurate
            return None
        # the envelope lands within a block; the waveform pins it to the sample
        top = refine(best[1] * ENV_BLOCK, 2 * ENV_BLOCK)
        if top[1] is None or top[0] < MIN_WAVE_CORR:
            return None
        self._delta[key] = top[1] - at
        return self._delta[key]

    def __call__(self, n, o, fuzzy: bool = False) -> Optional[Fraction]:
        if n.media is None or o.media is None:
            return None
        d = self._media_delta(n, o)
        if d is None and fuzzy:
            d = self._fuzzy_delta(n, o)
        if d is None:
            return None
        sr = self.new.source_for(n.media).sample_rate
        n_in_o_media = n.media_in + Fraction(d, sr)
        return o.src_in + (n_in_o_media - o.media_in)
