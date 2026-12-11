"""AAF reader on top of the vendored pyaaf2 (audited copy, MIT).

Walks the top composition's sound slots, and follows every source clip down
master mob -> file source mob (media) -> tape/import source mob (identity), the
same way the OMF reader does, so both produce identical Event lists.
"""
from __future__ import annotations

import math
import os
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from .media import AudioError, StreamSource, parse_header
from .model import Event, Media, Timeline
from .omf import resolve_media_path
from .timecode import Rate
from .vendor import aaf2
from .vendor.aaf2 import components as C
from .vendor.aaf2 import mobs as M


class AAFError(Exception):
    pass


def _frac(v, default=Fraction(0)) -> Fraction:
    if v is None:
        return default
    try:
        return Fraction(v.numerator, v.denominator)
    except AttributeError:
        return Fraction(v)


def _get(obj, key, default=None):
    try:
        if key in obj:
            return obj[key].value
    except Exception:
        pass
    return default


def _kind(seg) -> str:
    try:
        return (seg.media_kind or "").lower()
    except Exception:
        return ""


def _is_sound(seg) -> bool:
    return "sound" in _kind(seg)


class _Reader:
    def __init__(self, path: str, media_dirs: Optional[List[str]] = None):
        self.path = path
        try:
            self.f = aaf2.open(path, "r")
        except Exception as e:  # pyaaf2 raises a variety of errors on bad files
            raise AAFError("could not open AAF: %s" % e)
        self.media_dirs = [os.path.dirname(os.path.abspath(path))] + list(media_dirs or [])
        self.warnings: List[str] = []
        self.sources: Dict[str, StreamSource] = {}
        self._media_cache: Dict[str, Optional[Media]] = {}

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass

    # ------------------------------------------------------------ segments
    def component_at(self, seg, pos: int):
        for _ in range(16):
            if isinstance(seg, C.SourceClip):
                return seg, pos
            if isinstance(seg, C.Sequence):
                at = 0
                found = None
                for comp in seg.components:
                    length = comp.length or 0
                    if isinstance(comp, C.Transition):
                        at -= length
                        continue
                    if at <= pos < at + length:
                        found = (comp, pos - at)
                        break
                    at += length
                if not found:
                    return None, 0
                seg, pos = found
                continue
            if isinstance(seg, C.OperationGroup):
                ins = list(seg.segments)
                seg = ins[0] if ins else None
                continue
            if isinstance(seg, C.NestedScope):
                sl = list(seg.slots)
                seg = sl[-1] if sl else None
                continue
            if isinstance(seg, C.Selector):
                seg = _get(seg, "Selected")
                continue
            if isinstance(seg, C.EssenceGroup):
                ch = _get(seg, "Choices") or []
                seg = ch[0] if ch else None
                continue
            return None, 0
        return None, 0

    def op_gain(self, op) -> Optional[float]:
        try:
            name = (op.operation.name or "").lower()
        except Exception:
            name = ""
        if "gain" not in name:
            return None
        try:
            params = list(op.parameters)
        except Exception:
            return None
        for p in params:
            v = _get(p, "Value")
            if v is None:
                continue
            try:
                lin = float(v)
            except (TypeError, ValueError):
                continue
            return round(20 * math.log10(lin), 2) if lin > 0 else -144.0
        return None

    def walk(self, seg, pos: int, gain, out: list):
        if isinstance(seg, C.SourceClip):
            if seg.mob_id is not None and seg.mob_id.int != 0 and (seg.length or 0) > 0:
                out.append((seg, pos, seg.length, gain))
        elif isinstance(seg, C.Sequence):
            at = pos
            for comp in seg.components:
                clen = comp.length or 0
                if isinstance(comp, C.Transition):
                    at -= clen
                    continue
                self.walk(comp, at, gain, out)
                at += clen
        elif isinstance(seg, C.OperationGroup):
            g = self.op_gain(seg)
            ins = list(seg.segments)
            if ins:
                self.walk(ins[0], pos, (gain or 0) + g if g is not None else gain, out)
        elif isinstance(seg, C.NestedScope):
            sl = list(seg.slots)
            if sl:
                self.walk(sl[-1], pos, gain, out)
        elif isinstance(seg, C.Selector):
            s = _get(seg, "Selected")
            if s is not None:
                self.walk(s, pos, gain, out)
        elif isinstance(seg, C.EssenceGroup):
            ch = _get(seg, "Choices") or []
            if ch:
                self.walk(ch[0], pos, gain, out)

    # ------------------------------------------------------------ mobs
    def find_slot(self, mob, slot_id: int):
        for s in mob.slots:
            if s.slot_id == slot_id:
                return s
        sound = [s for s in mob.slots if _is_sound(s.segment)]
        return sound[0] if sound else None

    def timecode_of(self, mob) -> Optional[Tuple[Fraction, Rate]]:
        for s in mob.slots:
            seg = s.segment
            comps = list(seg.components) if isinstance(seg, C.Sequence) else [seg]
            for c in comps:
                if isinstance(c, C.Timecode):
                    fps = int(c.fps or 30)
                    er = _frac(getattr(s, "edit_rate", None), Fraction(fps))
                    rate = Rate.from_any(er if abs(float(er) - fps) < 1 else fps, bool(c.drop))
                    if rate.nominal != fps:
                        rate = Rate.from_nominal(fps, drop=bool(c.drop))
                    return Fraction(int(c.start or 0)) / rate.actual, rate
        return None

    def trace(self, clip):
        chain = []
        mob = clip.mob
        slot_id = clip.slot_id
        units = Fraction(clip.start or 0)
        carry = Fraction(0)
        for _ in range(12):
            if mob is None:
                break
            slot = self.find_slot(mob, slot_id)
            if slot is None:
                break
            rate = _frac(getattr(slot, "edit_rate", None), Fraction(48000))
            origin = int(_get(slot, "Origin", 0) or 0)
            pos = units + carry * rate
            chain.append((mob, slot, pos / rate))
            nxt, off = self.component_at(slot.segment, int(math.floor(pos)) + origin)
            if nxt is None or nxt.mob_id is None or nxt.mob_id.int == 0:
                break
            frac = pos - math.floor(pos)
            carry = (Fraction(off) + frac) / rate
            mob, slot_id, units = nxt.mob, nxt.slot_id, Fraction(nxt.start or 0)
        return chain

    def media_for(self, mob) -> Optional[Media]:
        key = str(mob.mob_id)
        if key in self._media_cache:
            return self._media_cache[key]
        m = None
        desc = mob.descriptor if isinstance(mob, M.SourceMob) else None
        name = mob.name or "audio"
        ess = None
        try:
            ess = mob.essence
        except Exception:
            ess = None
        if desc is not None and ess is not None:
            try:
                src = self._embedded(ess, desc)
                skey = "aaf:" + key
                self.sources[skey] = src
                m = Media("embedded", name, self.path, skey, src.channels, src.sample_rate,
                          Fraction(src.frames, src.sample_rate) if src.sample_rate else None)
            except AudioError as e:
                self.warnings.append("%s: %s" % (name, e))
        elif desc is not None and not isinstance(desc, (aaf2.essence.TapeDescriptor, aaf2.essence.ImportDescriptor)):
            paths = []
            try:
                for loc in desc.locator or []:
                    u = _get(loc, "URLString") or _get(loc, "Name")
                    if u:
                        paths.append(u)
            except Exception:
                pass
            if paths or isinstance(desc, (aaf2.essence.PCMDescriptor, aaf2.essence.WAVEDescriptor,
                                          aaf2.essence.AIFCDescriptor, aaf2.essence.MultipleDescriptor)):
                found = resolve_media_path(paths, name, self.media_dirs)
                sr = _frac(_get(desc, "SampleRate") or _get(desc, "AudioSamplingRate"), Fraction(48000))
                ch = int(_get(desc, "Channels", 1) or 1)
                m = Media("file" if found else "missing", name, found or (paths[0] if paths else ""), "",
                          ch, int(sr) if sr > 1000 else 48000)
        self._media_cache[key] = m
        return m

    def _embedded(self, ess, desc) -> StreamSource:
        opener = lambda: ess.open("r")  # noqa: E731
        st = opener()
        head = st.read(1 << 16)
        st.seek(0, 2)
        size = st.tell()
        if head[:4] in (b"RIFF", b"RF64", b"FORM"):
            info = parse_header(head, size)
            frames = info["data_len"] // max(1, info["channels"] * info["width"])
            return StreamSource(opener, info["channels"], info["width"], info["sample_rate"], frames,
                                info["big_endian"], info["is_float"], info["data_at"])
        summary = _get(desc, "Summary")
        if summary and bytes(summary[:4]) in (b"RIFF", b"FORM"):
            info = parse_header(bytes(summary) + b"\0" * 64)
            frames = size // max(1, info["channels"] * info["width"])
            return StreamSource(opener, info["channels"], info["width"], info["sample_rate"], frames,
                                info["big_endian"], info["is_float"])
        ch = int(_get(desc, "Channels", 1) or 1)
        bits = int(_get(desc, "QuantizationBits", 24) or 24)
        sr = _frac(_get(desc, "AudioSamplingRate") or _get(desc, "SampleRate"), Fraction(48000))
        width = (bits + 7) // 8
        frames = size // max(1, ch * width)
        return StreamSource(opener, ch, width, int(sr), frames, isinstance(desc, aaf2.essence.AIFCDescriptor))

    # ------------------------------------------------------------ timeline
    def pick_composition(self):
        comps = list(self.f.content.compositionmobs())
        if not comps:
            raise AAFError("the AAF holds no composition (sequence)")
        top = list(self.f.content.toplevel())
        if not top:
            used = set()
            for c in comps:
                for s in c.slots:
                    clips: list = []
                    self.walk(s.segment, 0, None, clips)
                    used.update(str(cl.mob_id) for cl, _, _, _ in clips)
            top = [c for c in comps if str(c.mob_id) not in used] or comps

        def size(c):
            n = 0
            for s in c.slots:
                if _is_sound(s.segment):
                    seg = s.segment
                    n += len(list(seg.components)) if isinstance(seg, C.Sequence) else 1
            return n
        top.sort(key=size, reverse=True)
        if len(top) > 1:
            self.warnings.append("AAF has %d sequences; using '%s'" % (len(top), top[0].name or "untitled"))
        return top[0]

    def read(self) -> Timeline:
        comp = self.pick_composition()
        tl = Timeline(self.path, "AAF", comp.name or os.path.basename(self.path))
        tc = self.timecode_of(comp)
        if tc:
            tl.start, tl.rate = tc
            tl.has_timecode = True
        else:
            for s in comp.slots:
                if "picture" in _kind(s.segment):
                    tl.rate = Rate.from_any(_frac(s.edit_rate))
                    break
            tl.warnings.append("no timecode track; timeline starts at 00:00:00:00")
        idx = 0
        rates = []
        for slot in comp.slots:
            if not _is_sound(slot.segment) or not hasattr(slot, "edit_rate"):
                continue
            idx += 1
            tname = slot.name or "A%d" % idx
            tl.tracks.append(tname)
            rate = _frac(slot.edit_rate, Fraction(48000))
            rates.append(rate)
            origin = int(_get(slot, "Origin", 0) or 0)
            clips: list = []
            self.walk(slot.segment, 0, None, clips)
            for clip, pos, length, gain in clips:
                tl.events.append(self.make_event(tl, tname, idx, clip, Fraction(pos - origin), length, rate, gain))
        for r in rates:
            if r >= 8000:
                tl.sample_rate = int(r)
                break
        else:
            sr = [e.media.sample_rate for e in tl.events if e.media]
            if sr:
                tl.sample_rate = max(set(sr), key=sr.count)
        tl.warnings = self.warnings + tl.warnings
        missing = sorted({e.media.name for e in tl.events if e.media and e.media.kind == "missing"})
        if missing:
            tl.warnings.append("%d linked file(s) not found, e.g. %s" % (len(missing), ", ".join(missing[:3])))
        tl.events.sort(key=lambda e: (e.rec_in, e.track_index))
        return tl

    def make_event(self, tl, tname, idx, clip, pos: Fraction, length: int, rate: Fraction, gain) -> Event:
        rec_in = tl.start + pos / rate
        rec_out = rec_in + Fraction(length) / rate
        chain = self.trace(clip)
        media = None
        media_in = Fraction(0)
        channel = 1
        for mob, slot, t in chain:
            if isinstance(mob, M.SourceMob):
                m = self.media_for(mob)
                if m:
                    media, media_in = m, t
                    if m.channels > 1:
                        phys = _get(slot, "PhysicalTrackNumber")
                        if phys:
                            channel = int(phys)
                        else:
                            sound = [s.slot_id for s in mob.slots if _is_sound(s.segment)]
                            channel = sound.index(slot.slot_id) + 1 if slot.slot_id in sound else 1
                    break
        name = _get(clip, "Name") or (chain[0][0].name if chain else "") or ""
        if chain:
            deep_mob, _, deep_t = chain[-1]
            src_uid = "aaf:%s" % deep_mob.mob_id
            src_name = deep_mob.name or (media.name if media else "")
        else:
            deep_mob, deep_t = None, Fraction(0)
            src_uid, src_name = "aaf:%s" % clip.mob_id, ""
        src_tc = src_rate = None
        if deep_mob is not None:
            tcs = self.timecode_of(deep_mob)
            if tcs:
                src_tc, src_rate = tcs[0] + deep_t, tcs[1]
        return Event(tname, idx, name or src_name or "clip", rec_in, rec_out, src_uid, src_name, deep_t,
                     media, media_in, channel, gain, src_tc, src_rate)


def read_aaf(path: str, media_dirs: Optional[List[str]] = None):
    r = _Reader(path, media_dirs)
    tl = r.read()
    return tl, r.sources, r
