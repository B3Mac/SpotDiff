"""Timecode helpers. All times inside SpotDiff are exact Fractions of a second."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class Rate:
    """A timecode rate: `actual` frames per second (24000/1001 for 23.976) and
    the `nominal` integer the labels count in (24), plus drop-frame."""
    actual: Fraction
    nominal: int
    drop: bool = False

    @property
    def label(self) -> str:
        a = float(self.actual)
        txt = ("%.3f" % a).rstrip("0").rstrip(".") if a != int(a) else str(int(a))
        return txt + (" DF" if self.drop else "")

    @staticmethod
    def from_any(rate, drop: bool = False) -> "Rate":
        """Normalise whatever a file stores (24, 2997/100, 30000/1001, 23.976...)."""
        value = float(Fraction(rate))
        nominal = int(round(value))
        if nominal <= 0:
            return DEFAULT_RATE
        if abs(value - nominal) < 0.001:
            return Rate(Fraction(nominal), nominal, False)
        if abs(value - nominal * 1000 / 1001) < 0.01:
            return Rate(Fraction(nominal * 1000, 1001), nominal, drop and nominal in (30, 60))
        return Rate(Fraction(rate).limit_denominator(1001), nominal, False)

    @staticmethod
    def from_nominal(fps: int, ntsc: bool = False, drop: bool = False) -> "Rate":
        actual = Fraction(fps * 1000, 1001) if ntsc else Fraction(fps)
        return Rate(actual, fps, drop)


DEFAULT_RATE = Rate.from_nominal(24, ntsc=True)


def _df_drop(rate: Rate) -> int:
    return 2 if rate.nominal == 30 else 4


def frames_to_tc(frames: int, rate: Rate) -> str:
    """Frame count (at the actual rate) to HH:MM:SS:FF (; for drop frame)."""
    neg = frames < 0
    f = abs(int(frames))
    n = rate.nominal
    if rate.drop:
        d = _df_drop(rate)
        per10 = n * 600 - d * 9
        per1 = n * 60 - d
        tens, rem = divmod(f, per10)
        if rem > d:
            f += d * 9 * tens + d * ((rem - d) // per1)
        else:
            f += d * 9 * tens
    ff = f % n
    ss = (f // n) % 60
    mm = (f // (n * 60)) % 60
    hh = f // (n * 3600)
    sep = ";" if rate.drop else ":"
    return "%s%02d:%02d:%02d%s%02d" % ("-" if neg else "", hh, mm, ss, sep, ff)


def tc_to_frames(tc: str, rate: Rate) -> int:
    parts = tc.replace(";", ":").replace(".", ":").split(":")
    hh, mm, ss, ff = (int(p) for p in parts[:4])
    n = rate.nominal
    total = ((hh * 60 + mm) * 60 + ss) * n + ff
    if rate.drop:
        d = _df_drop(rate)
        mins = hh * 60 + mm
        total -= d * (mins - mins // 10)
    return total


def seconds_to_tc(t: Fraction, rate: Rate, subframes: bool = False) -> str:
    frames = Fraction(t) * rate.actual
    whole = int(frames // 1) if frames >= 0 else -int((-frames) // 1)
    out = frames_to_tc(whole, rate)
    if subframes:
        sub = int(round(float(abs(frames - whole)) * 100))
        if sub:
            out += ".%02d" % min(sub, 99)
    return out


def tc_to_seconds(tc: str, rate: Rate) -> Fraction:
    return Fraction(tc_to_frames(tc, rate)) / rate.actual


def offset_label(delta: Fraction, rate: Rate) -> str:
    """A signed offset in the words an editor uses: +1s 02f, -3f, +12 samples."""
    if delta == 0:
        return "0"
    sign = "+" if delta > 0 else "-"
    frames = abs(delta) * rate.actual
    if frames < Fraction(1, 2):
        return "%s%.1f ms" % (sign, float(abs(delta)) * 1000)
    whole = int(round(frames))
    approx = "~" if abs(frames - whole) > Fraction(1, 20) else ""
    s, f = divmod(whole, rate.nominal)
    bits = []
    if s:
        m, s = divmod(s, 60)
        if m:
            bits.append("%dm" % m)
        bits.append("%ds" % s)
    if f or not bits:
        bits.append("%02df" % f if bits else "%df" % f)
    return approx + sign + " ".join(bits)
