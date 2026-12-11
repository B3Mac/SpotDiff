"""Turn a diff into rows (for the app and CSV) and a plain-text change list."""
from __future__ import annotations

import csv
import os
from fractions import Fraction
from typing import List

from .diff import DiffResult, KINDS
from .model import Timeline
from .timecode import offset_label, seconds_to_tc


def _tc(t, rate):
    return seconds_to_tc(t, rate) if t is not None else ""


def rows(diff: DiffResult) -> List[dict]:
    r = diff.rate
    old_r = diff.old.rate
    out = []
    for c in diff.changes:
        ev = c.event
        src_tc = ""
        if ev.src_tc is not None:
            src_tc = seconds_to_tc(ev.src_tc, ev.src_tc_rate or r)
        out.append({
            "id": c.id,
            "kind": c.kind,
            "track": ev.track,
            "track_index": ev.track_index,
            "old_track": c.old.track if c.old else "",
            "clip": ev.name,
            "source": ev.src_name,
            "source_tc": src_tc,
            "new_in": _tc(c.new.rec_in, r) if c.new else "",
            "new_out": _tc(c.new.rec_out, r) if c.new else "",
            "old_in": _tc(c.old.rec_in, old_r) if c.old else "",
            "old_out": _tc(c.old.rec_out, old_r) if c.old else "",
            "at": float(c.at),
            "length": float(ev.length),
            "old_len": float(c.old.length) if c.old else None,
            "new_len": float(c.new.length) if c.new else None,
            "old_track_index": c.old.track_index if c.old else None,
            "new_track_index": c.new.track_index if c.new else None,
            "old_at": float(c.old.rec_in) if c.old else None,
            "new_at": float(c.new.rec_in) if c.new else None,
            "shift": offset_label(c.shift, r) if c.shift else "",
            "shift_s": float(c.shift),
            "detail": diff.describe(c),
            "gain": c.new.gain_db if c.new else (c.old.gain_db if c.old else None),
            "media": (ev.media.kind if ev.media else "missing"),
            "spottable": c.spottable and ev.media is not None and ev.media.kind != "missing",
        })
    return out


def timeline_info(tl: Timeline) -> dict:
    s = tl.summary()
    s["start"] = seconds_to_tc(tl.start, tl.rate)
    s["end"] = seconds_to_tc(tl.end, tl.rate)
    s["start_s"] = float(tl.start)
    s["end_s"] = float(tl.end)
    s["rate_actual"] = float(tl.rate.actual)
    s["rate_nominal"] = tl.rate.nominal
    s["rate_drop"] = tl.rate.drop
    s["track_names"] = list(tl.tracks)
    return s


def suggested_anchor(tl: Timeline) -> str:
    """The cut's first frame of action: the next whole hour when the cut starts
    in the last 10 s before one (a 2-pop / leader pre-roll), else its start."""
    r = tl.rate
    start_tc = seconds_to_tc(tl.start, r)
    hh = int(start_tc.lstrip("-").split(":")[0])
    if start_tc.endswith(":00:00:00") or start_tc.endswith(":00:00;00"):
        return start_tc
    frames = tc_to_frames_safe("%02d:00:00:00" % ((hh + 1) % 24), r)
    if frames is not None:
        t = Fraction(frames) / r.actual
        if Fraction(0) <= t - tl.start <= 10:
            return seconds_to_tc(t, r)
    return start_tc


def tc_to_frames_safe(tc: str, r):
    from .timecode import tc_to_frames
    try:
        return tc_to_frames(tc, r)
    except Exception:
        return None


def summary(diff: DiffResult) -> dict:
    counts = diff.counts()
    groups = []
    for g in diff.groups():
        groups.append({"kind": g.kind, "at": seconds_to_tc(g.start, diff.rate), "at_s": float(g.start),
                       "end_s": float(g.end), "shift": offset_label(g.shift, diff.rate) if g.shift else "",
                       "count": len(g.changes), "ids": [c.id for c in g.changes]})
    return {
        "counts": counts,
        "changed": sum(v for k, v in counts.items() if k != "unchanged"),
        "old": timeline_info(diff.old),
        "new": timeline_info(diff.new),
        "rows": rows(diff),
        "groups": groups,
        "tracks": list(dict.fromkeys(diff.new.tracks + diff.old.tracks)),
        "tolerance_ms": round(float(diff.tolerance) * 1000, 1),
        "anchor": suggested_anchor(diff.new),
    }


def write_csv(diff: DiffResult, path: str) -> None:
    cols = ["id", "kind", "track", "old_track", "clip", "new_in", "new_out", "old_in", "old_out", "shift",
            "detail", "source", "source_tc", "gain", "media"]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for row in rows(diff):
            w.writerow(row)


def text(diff: DiffResult, include_unchanged: bool = False) -> str:
    r = diff.rate
    c = diff.counts()
    lines = ["%s  ->  %s" % (diff.old.file_name, diff.new.file_name),
             "  ".join("%d %s" % (c[k], k) for k in KINDS if c[k]), ""]
    for ch in diff.changes:
        if ch.kind == "unchanged" and not include_unchanged:
            continue
        ev = ch.event
        lines.append("%4d  %-9s %s  %-10s %-28s %s" % (ch.id, ch.kind.upper(), seconds_to_tc(ch.at, r),
                                                     ev.track[:10], ev.name[:28], diff.describe(ch)))
    return "\n".join(lines)
