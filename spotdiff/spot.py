"""Get the changes into Pro Tools.

Two ways out, sharing one plan:
  * spot_to_protools(): live, over PTSL (Pro Tools 2025.6+). Media is imported
    to the clip list, clips are cut from it at the exact source in/out (so the
    handles stay in the file), each clip is spotted onto a new track named after
    its source track, and every group of changes gets a marker.
  * export_wavs(): one timestamped BWF per change, for older Pro Tools or for
    anyone else. Import them and spot to original time stamp.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable, Dict, List, Optional, Set, Tuple

from .diff import Change, DiffResult
from .load import Loaded
from .media import AudioSource, write_wav
from .timecode import Rate, offset_label, seconds_to_tc, tc_to_seconds

SPOT_KINDS = ("added", "moved", "trimmed", "level")
MARKER_WORD = {"added": "ADD", "moved": "MOVE", "trimmed": "TRIM", "level": "LEVEL", "removed": "GONE"}
MARKER_COLOR = {"added": 9, "moved": 5, "trimmed": 3, "level": 13, "removed": 1}


@dataclass
class Placement:
    """Line up a moment of the new cut with a place in the session.

    cut_tc:      timecode in the new cut (usually its first frame of action)
    session_tc:  where that moment goes in the session, or
    marker:      a session marker (number or name) to put it on instead
    Leave cut_tc empty to spot at the cut's own timecode."""
    cut_tc: str = ""
    session_tc: str = ""
    marker: str = ""

    @property
    def active(self) -> bool:
        return bool(self.cut_tc and (self.session_tc or self.marker))


@dataclass
class SpotOptions:
    kinds: Set[str] = field(default_factory=lambda: {"added", "moved", "trimmed"})
    only_ids: Optional[Set[int]] = None   # an explicit selection wins over kinds
    prefix: str = "DIFF "
    markers: bool = True
    marker_removed: bool = True
    handles: Fraction = Fraction(3)       # seconds kept either side when we have to write media
    place: Placement = field(default_factory=Placement)

    def wants(self, ch: Change) -> bool:
        if not ch.spottable:
            return False
        if self.only_ids is not None:
            return ch.id in self.only_ids
        return ch.kind in self.kinds


@dataclass
class SpotReport:
    clips: int = 0
    tracks: List[str] = field(default_factory=list)
    markers: int = 0
    files: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    session: str = ""

    def as_dict(self) -> dict:
        return {"clips": self.clips, "tracks": self.tracks, "markers": self.markers, "files": self.files,
                "skipped": self.skipped, "warnings": self.warnings, "session": self.session}


def safe_name(text: str, limit: int = 60) -> str:
    t = re.sub(r"[^\w .-]+", "_", text, flags=re.UNICODE).strip(" ._")
    return (t or "clip")[:limit]


def marker_label(diff: DiffResult, kind: str, changes: List[Change]) -> str:
    word = MARKER_WORD.get(kind, kind.upper())
    if kind in ("moved",) and changes[0].shift:
        txt = "%s %s" % (word, offset_label(changes[0].shift, diff.rate))
    else:
        txt = "%s %s" % (word, changes[0].event.name)
    if len(changes) > 1:
        txt += " x%d" % len(changes)
    return txt[:31]


def marker_comment(diff: DiffResult, changes: List[Change]) -> str:
    lines = []
    for c in changes:
        lines.append("#%d %s %s: %s" % (c.id, c.event.track, c.event.name, diff.describe(c)))
    return "\n".join(lines)


# ---------------------------------------------------------------- placement

_TC = re.compile(r"^\s*-?\d{1,2}[:;.]\d{2}[:;.]\d{2}[:;.]\d{2}(\.\d+)?\s*$")


def marker_seconds(text: str, rate: Rate, start_s: Fraction, start_samples: int, sr: int) -> Fraction:
    """A Pro Tools memory-location time (timecode, or samples) in seconds."""
    from .ptsl import PTSLError
    t = (text or "").strip()
    if _TC.match(t):
        return tc_to_seconds(t, rate)
    if re.match(r"^-?\d+$", t):
        return start_s + Fraction(int(t) - start_samples, sr)
    raise PTSLError("Can't read the marker time '%s'. Set Pro Tools' main counter to Timecode or Samples." % t)


def find_marker(locations: List[dict], wanted: str) -> Optional[dict]:
    w = str(wanted).strip()
    for m in locations:
        if str(m.get("number", "")) == w:
            return m
    for m in locations:
        if str(m.get("name", "")).strip().lower() == w.lower():
            return m
    return None


def resolve_offset(diff: DiffResult, place: Placement, pt=None, session=None) -> Fraction:
    """Seconds to add to every new-cut position. `session` = (rate, start_s,
    start_samples, sample_rate) of the open session, needed for markers."""
    from .ptsl import PTSLError
    if not place or not place.active:
        return Fraction(0)
    try:
        cut_s = tc_to_seconds(place.cut_tc, diff.rate)
    except (ValueError, IndexError):
        raise PTSLError("'%s' isn't a timecode (HH:MM:SS:FF)" % place.cut_tc)
    if place.marker:
        if pt is None or session is None:
            raise PTSLError("Lining up to a marker needs Pro Tools open with the session")
        m = find_marker(pt.memory_locations(), place.marker)
        if m is None:
            raise PTSLError("No marker '%s' in the session" % place.marker)
        rate, start_s, start_samples, sr = session
        dest = marker_seconds(str(m.get("start_time", "")), rate, start_s, start_samples, sr)
    else:
        rate = session[0] if session else diff.rate
        try:
            dest = tc_to_seconds(place.session_tc, rate)
        except (ValueError, IndexError):
            raise PTSLError("'%s' isn't a timecode (HH:MM:SS:FF)" % place.session_tc)
    return dest - cut_s


def session_timing(pt):
    """(rate, start seconds, start in Pro Tools samples, sample rate, warning)."""
    sr = pt.sample_rate()
    fps, ntsc, drop = pt.timecode_rate()
    prate = Rate.from_nominal(fps, ntsc, drop)
    start_tc = pt.start_time() or "00:00:00:00"
    start_s = tc_to_seconds(start_tc, prate)
    start_samples = pt.tc_to_samples(start_tc)
    warn = None
    if start_samples is None:
        start_samples = _frames(start_s, sr)
        warn = "Couldn't ask Pro Tools for sample positions; assumed they count from 00:00:00:00"
    return prate, start_s, start_samples, sr, warn


# ---------------------------------------------------------------- media prep

_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def _file_label(ev) -> str:
    """A readable file name for media written into the session."""
    name = ev.media.name if ev.media else ""
    if not name or _GUID.match(name):
        name = ev.name or ev.src_name or "clip"
        side = ev.track.rsplit("_", 1)[-1] if "_" in ev.track else ""
        if side.upper() in ("L", "R", "C", "LFE", "LS", "RS"):
            name += "." + side.upper()
    return name


def _why_no_audio(ev) -> str:
    if ev is None or ev.media is None:
        return "no audio linked to this clip"
    if ev.media.kind == "missing":
        return "linked file not found (%s)" % ev.media.name
    if ev.media.kind == "file":
        return "can't read %s (WAV and AIFF only)" % os.path.basename(ev.media.path)
    return "couldn't read the embedded audio"


class _Region:
    def __init__(self, source: AudioSource, channel: int, name: str):
        self.source = source
        self.channel = channel
        self.name = name
        self.lo: Optional[int] = None
        self.hi: Optional[int] = None

    def need(self, a: int, b: int):
        self.lo = a if self.lo is None else min(self.lo, a)
        self.hi = b if self.hi is None else max(self.hi, b)


def _frames(t: Fraction, sr: int) -> int:
    return int(round(Fraction(t) * sr))


def prepare_media(diff: DiffResult, new: Loaded, chosen: List[Change], folder: str,
                  handles: Fraction, report: SpotReport) -> Dict[int, Tuple[str, int, int]]:
    """Write one mono WAV per (media, channel) covering every chosen clip plus
    handles. Returns {change id: (file path, start frame, end frame)}."""
    os.makedirs(folder, exist_ok=True)
    regions: Dict[Tuple[str, int], _Region] = {}
    wanted: Dict[int, Tuple[Tuple[str, int], int, int]] = {}
    for ch in chosen:
        ev = ch.new
        src = new.source_for(ev.media) if ev else None
        if ev is None or src is None:
            report.skipped.append("#%d %s: %s" % (ch.id, ch.event.name, _why_no_audio(ev)))
            continue
        a = _frames(ev.media_in, src.sample_rate)
        b = a + _frames(ev.length, src.sample_rate)
        key = (ev.media.path + "|" + ev.media.key + "|" + ev.media.name, ev.channel)
        if key not in regions:
            # name the file after the clip (embedded media is often named by GUID)
            regions[key] = _Region(src, min(ev.channel, src.channels), _file_label(ev))
        regions[key].need(a, b)
        wanted[ch.id] = (key, a, b)
    files: Dict[Tuple[str, int], Tuple[str, int]] = {}
    used_names: Set[str] = set()
    for key, reg in regions.items():
        src = reg.source
        h = _frames(handles, src.sample_rate)
        lo = max(0, (reg.lo or 0) - h)
        hi = min(src.frames, (reg.hi or 0) + h)
        stem = safe_name(os.path.splitext(reg.name)[0])
        if src.channels > 1:
            stem += ".%d" % reg.channel
        base = stem
        n = 1
        while base.lower() in used_names:
            n += 1
            base = "%s_%d" % (stem, n)
        used_names.add(base.lower())
        path = os.path.join(folder, base + ".wav")
        write_wav(path, src, lo, hi - lo, reg.channel if src.channels > 1 else None,
                  time_ref=None, description="SpotDiff media from %s" % reg.name)
        files[key] = (path, lo)
        report.files.append(path)
    out = {}
    for cid, (key, a, b) in wanted.items():
        path, lo = files[key]
        out[cid] = (path, a - lo, b - lo)
    return out


# ---------------------------------------------------------------- live spot

def spot_to_protools(diff: DiffResult, new: Loaded, opts: SpotOptions,
                     progress: Optional[Callable[[str], None]] = None, client=None) -> SpotReport:
    from .ptsl import Client, PTSLError

    say = progress or (lambda s: None)
    rep = SpotReport()
    say("Connecting to Pro Tools")
    pt = client or Client()
    try:
        rep.session = pt.session_name()
        if not pt.has_clip_commands:
            raise PTSLError("Spotting needs Pro Tools 2025.6 or later (found PTSL %s). Use Export WAVs instead."
                            % ".".join(map(str, pt.server_version)))
        prate, start_s, start_samples, sr, warn = session_timing(pt)
        if warn:
            rep.warnings.append(warn)
        offset = resolve_offset(diff, opts.place, pt, (prate, start_s, start_samples, sr))
        if offset:
            rep.warnings.append("Placed %s later than the cut's own timecode" % offset_label(offset, prate)
                                if offset > 0 else "Placed %s earlier than the cut's own timecode"
                                % offset_label(-offset, prate))
        if prate.actual != diff.rate.actual:
            rep.warnings.append("Session runs at %s but the new cut is %s; clips are placed by real time"
                                % (prate.label, diff.rate.label))
        if sr != diff.new.sample_rate:
            rep.warnings.append("Session is %d Hz, the new cut's media is %d Hz" % (sr, diff.new.sample_rate))

        def at(t: Fraction) -> int:
            return start_samples + _frames(t + offset - start_s, sr)

        chosen = [c for c in diff.changes if opts.wants(c)]
        firsts = [c.new.rec_in for c in chosen] + ([g.start for g in diff.groups()] if opts.markers else [])
        if firsts and min(firsts) + offset < start_s:
            raise PTSLError("That line-up puts clips before the session start (%s). Nothing was changed."
                            % seconds_to_tc(start_s, prate))
        session_path = pt.session_path()
        folder = os.path.join(os.path.dirname(session_path), "Audio Files",
                              "SpotDiff " + safe_name(os.path.splitext(diff.new.file_name)[0])) \
            if session_path else os.path.join(os.path.dirname(diff.new.path),
                                              "SpotDiff " + safe_name(os.path.splitext(diff.new.file_name)[0]))
        if chosen:
            say("Writing media for %d clip(s)" % len(chosen))
            placed = prepare_media(diff, new, chosen, folder, opts.handles, rep)
            paths = sorted({p for p, _, _ in placed.values()})
            say("Importing %d file(s) to the clip list" % len(paths))
            ids = pt.import_to_clip_list(paths)
            ids = {os.path.realpath(k): v for k, v in ids.items()}
            specs, order = [], []
            for ch in chosen:
                if ch.id not in placed:
                    continue
                path, a, b = placed[ch.id]
                fid = ids.get(os.path.realpath(path))
                if not fid:
                    rep.skipped.append("#%d %s: Pro Tools didn't import %s" % (ch.id, ch.event.name, os.path.basename(path)))
                    continue
                specs.append({"name": safe_name(ch.event.name, 31), "file_id": fid, "start": a, "end": b})
                order.append(ch)
            say("Cutting %d clip(s)" % len(specs))
            clip_ids: List[str] = []
            for i in range(0, len(specs), 100):
                clip_ids += pt.create_clips(specs[i:i + 100])
            tracks: Dict[str, str] = {}
            for name in diff.new.tracks:
                if any(c.new.track == name for c in order):
                    say("Making track %s%s" % (opts.prefix, name))
                    tracks[name] = pt.new_track((opts.prefix + name)[:31])
                    rep.tracks.append(tracks[name])
            for ch, cid in zip(order, clip_ids):
                if not cid:
                    rep.skipped.append("#%d %s: Pro Tools didn't make the clip" % (ch.id, ch.event.name))
                    continue
                say("Spotting #%d %s" % (ch.id, ch.event.name))
                pt.spot(cid, tracks[ch.new.track], at(ch.new.rec_in))
                rep.clips += 1
        if opts.markers:
            taken = set(pt.memory_location_numbers())
            nxt = max(taken | {0}) + 1
            for g in diff.groups():
                if g.kind == "removed" and not opts.marker_removed:
                    continue
                if g.kind != "removed" and not any(opts.wants(c) or c.kind == "level" for c in g.changes):
                    continue
                while nxt in taken:
                    nxt += 1
                pt.marker(nxt, marker_label(diff, g.kind, g.changes), at(g.start),
                          marker_comment(diff, g.changes), MARKER_COLOR.get(g.kind, 0))
                taken.add(nxt)
                rep.markers += 1
        say("Done")
        return rep
    except PTSLError:
        raise
    finally:
        if client is None:
            pt.close()


# ---------------------------------------------------------------- WAV export

def export_wavs(diff: DiffResult, new: Loaded, opts: SpotOptions, folder: str,
                progress: Optional[Callable[[str], None]] = None) -> SpotReport:
    say = progress or (lambda s: None)
    rep = SpotReport()
    offset = resolve_offset(diff, opts.place) if opts.place.active and not opts.place.marker else Fraction(0)
    if opts.place.active and opts.place.marker:
        from .ptsl import Client
        pt = Client(timeout=5)
        try:
            prate, start_s, start_samples, sr, _ = session_timing(pt)
            offset = resolve_offset(diff, opts.place, pt, (prate, start_s, start_samples, sr))
        finally:
            pt.close()
    os.makedirs(folder, exist_ok=True)
    for ch in diff.changes:
        if not opts.wants(ch):
            continue
        ev = ch.new
        src = new.source_for(ev.media)
        if src is None:
            rep.skipped.append("#%d %s: %s" % (ch.id, ev.name, _why_no_audio(ev)))
            continue
        a = _frames(ev.media_in, src.sample_rate)
        n = _frames(ev.length, src.sample_rate)
        name = "%03d %s %s %s.wav" % (ch.id, MARKER_WORD[ch.kind], safe_name(ev.track, 20), safe_name(ev.name, 40))
        path = os.path.join(folder, name)
        say("Writing %s" % name)
        write_wav(path, src, a, n, ev.channel if src.channels > 1 else None,
                  time_ref=_frames(ev.rec_in + offset, src.sample_rate),
                  description="%s %s at %s: %s" % (MARKER_WORD[ch.kind], ev.name,
                                                   seconds_to_tc(ev.rec_in + offset, diff.rate), diff.describe(ch)))
        rep.files.append(path)
        rep.clips += 1
    return rep
