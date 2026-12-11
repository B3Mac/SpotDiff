"""OMF 2.0 reader.

Two layers. The Bento container: the last 24 bytes are a label (magic
A4 43 4D A5 48 64 72 D7, flags, TOC block size in KB, major/minor version, TOC
offset, TOC size). Major 2 means little-endian, 512 big-endian; 1 / 256 is OMF 1,
which is not read. The TOC is a stream of one-byte codes (new object, new
property, new type, then values held inline or as offset+length into the file).
Property and type ids are themselves objects whose string value is their name.

The OMF object model on top: every object has OMFI:OOBJ:ObjClass. A composition
mob (CMOB) has slots (MSLT) holding a segment at an edit rate; source clips
(SCLP) point at another mob by UID and track; we follow master (MMOB) and file
source mobs (SMOB) down to the media (MDAT: WAVE / AIFC) or a linked file, and on
to the tape/import mob the media was cut from, which is the identity we diff on.

Written from the OMF 2.0 spec as described by the open Omfoo reader and Ardour's
omftool; no code from either is used.
"""
from __future__ import annotations

import math
import mmap
import os
import struct
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from .media import AudioError, FragmentSource, parse_header
from .model import Event, Media, Timeline
from .timecode import Rate, DEFAULT_RATE

MAGIC = bytes.fromhex("a4434da5486472d7")
EXT_MAGIC = bytes.fromhex("a5434da5486472d7")  # 64-bit "extended" label, just before the normal one
# bytes following each TOC code
TOC_SIZES = {1: 12, 2: 8, 3: 4, 4: 4, 5: 8, 6: 8, 7: 12, 8: 12, 9: 0, 10: 4, 11: 4, 12: 4, 13: 4, 14: 4,
             15: 4, 16: 4, 17: 4, 18: 8, 19: 8, 20: 8, 21: 12, 22: 12, 23: 12, 25: 16, 26: 16}
STRING_TYPE = 21


class OMFError(Exception):
    pass


Frag = object  # bytes (inline) or (offset, length)


class Bento:
    def __init__(self, path: str):
        self.path = path
        self._fh = open(path, "rb")
        size = os.fstat(self._fh.fileno()).st_size
        if size < 64:
            raise OMFError("file is too small to be an OMF")
        self.data = mmap.mmap(self._fh.fileno(), 0, access=mmap.ACCESS_READ)
        label = self.data[size - 24:size]
        if label[:8] != MAGIC:
            raise OMFError("not an OMF file (no Bento label at the end)")
        major = struct.unpack("<H", label[12:14])[0]
        # 1 / 256 = Bento 1.0d4 (fixed 24-byte TOC entries), 2 / 512 = 1.0d5 (packed TOC).
        # The byte order follows from which way round the number reads.
        if major not in (1, 2, 256, 512):
            raise OMFError("unknown OMF container version")
        self.E = "<" if major in (1, 2) else ">"
        E = self.E
        bento_v1 = major in (1, 256)
        block = struct.unpack(E + "H", label[10:12])[0] * 1024
        minor = struct.unpack(E + "H", label[14:16])[0]
        toc_at, toc_size = struct.unpack(E + "II", label[16:24])
        ext = self.data[size - 48:size - 24] if size >= 48 else b""
        if toc_size == 0 and minor == 1 and ext[:8] == EXT_MAGIC:
            toc_at, toc_size = struct.unpack(E + "QQ", ext[8:24])  # files over 4 GB
        if toc_at + toc_size > size or toc_size < 24 or (not bento_v1 and block <= 0):
            raise OMFError("OMF file is truncated or damaged")
        toc = self.data[toc_at:toc_at + toc_size]
        if bento_v1:
            raw = self._toc_v1(toc, toc_at)
        else:
            raw = self._toc_v2(toc, toc_at, block)
        names: Dict[int, str] = {}
        for o, ps in raw.items():
            for _, (t, frags) in ps.items():
                if t == STRING_TYPE:
                    names[o] = self._join(frags).split(b"\0", 1)[0].decode("latin-1")
        self.props: Dict[int, Dict[str, Tuple[str, List[Frag]]]] = {
            o: {names.get(p, str(p)): (names.get(t, str(t)), frags) for p, (t, frags) in ps.items()}
            for o, ps in raw.items()
        }

    def _toc_v1(self, toc: bytes, toc_at: int):
        """Bento 1.0d4: an array of 24-byte entries (object, property, type,
        offset or immediate bytes, length, generation, flags)."""
        E = self.E
        raw: Dict[int, Dict[int, Tuple[int, List[Frag]]]] = {}
        if len(toc) % 24:
            raise OMFError("damaged OMF table of contents")
        for i in range(0, len(toc), 24):
            obj, prop, typ, off, length, _gen, flags = struct.unpack(E + "IIIIIHH", toc[i:i + 24])
            if flags & 1:  # immediate: the value sits in the offset field
                frag: Frag = bytes(toc[i + 12:i + 12 + min(length, 4)])
            else:
                frag = (off, length)
            raw.setdefault(obj, {}).setdefault(prop, (typ, []))[1].append(frag)
        return raw

    def _toc_v2(self, toc: bytes, toc_at: int, block: int):
        """Bento 1.0d5: a byte-coded stream split into fixed-size buffers."""
        E = self.E
        raw: Dict[int, Dict[int, Tuple[int, List[Frag]]]] = {}
        i = obj = prop = typ = 0
        n = len(toc)
        while i < n:
            c = toc[i]
            if c == 0xFF:
                i += 1
                continue
            if c in (0, 24):  # padding / end of this TOC buffer
                i = (i // block + 1) * block
                continue
            if c not in TOC_SIZES:
                raise OMFError("damaged OMF table of contents (code %d at %d)" % (c, toc_at + i))
            body = toc[i + 1:i + 1 + TOC_SIZES[c]]
            frag = None
            if c == 1:
                obj, prop, typ = struct.unpack(E + "III", body)
            elif c == 2:
                prop, typ = struct.unpack(E + "II", body)
            elif c == 3:
                (typ,) = struct.unpack(E + "I", body)
            elif c in (5, 6):
                frag = struct.unpack(E + "II", body)
            elif c in (7, 8):
                frag = struct.unpack(E + "QI", body)
            elif c in (25, 26):
                frag = struct.unpack(E + "QQ", body)
            elif 9 <= c <= 13:
                frag = bytes(body[:c - 9])
            elif c == 14:
                frag = bytes(body)
            if frag is not None:
                raw.setdefault(obj, {}).setdefault(prop, (typ, []))[1].append(frag)
            i += 1 + TOC_SIZES[c]
        return raw

    def _join(self, frags: List[Frag]) -> bytes:
        return b"".join(f if isinstance(f, bytes) else self.data[f[0]:f[0] + f[1]] for f in frags)

    def file_ranges(self, o: int, name: str) -> List[Tuple[int, int]]:
        """Byte ranges in the file for a property value (no inline bytes)."""
        entry = self.props.get(o, {}).get(name)
        if not entry:
            return []
        return [f for f in entry[1] if not isinstance(f, bytes)]

    def close(self):
        try:
            self.data.close()
        finally:
            self._fh.close()


class OMF(Bento):
    def __init__(self, path: str):
        super().__init__(path)
        names = set()
        for ps in self.props.values():
            names.update(ps)
        if not any(n.startswith("OMFI:HEAD:") for n in names) and \
                any(n in names for n in ("OMFI:ObjectSpine", "OMFI:ByteOrder", "OMFI:Version")):
            raise OMFError("this is OMF 1 - re-export it as OMF 2")
        head = next((o for o in self.props if self.cls(o) == "HEAD"), None)
        if head is not None:
            bo = self.raw(head, "OMFI:HEAD:ByteOrder")[:2]
            if bo == b"II":
                self.E = "<"
            elif bo == b"MM":
                self.E = ">"
        self.head = head

    def has(self, o: int, name: str) -> bool:
        return name in self.props.get(o, {})

    def raw(self, o: int, name: str) -> bytes:
        entry = self.props.get(o, {}).get(name)
        return self._join(entry[1]) if entry else b""

    def cls(self, o: int) -> str:
        return self.raw(o, "OMFI:OOBJ:ObjClass")[:4].decode("latin-1")

    def int(self, o: int, name: str, default: int = 0) -> int:
        b = self.raw(o, name)
        fmt = {1: "b", 2: "h", 4: "i", 8: "q"}.get(len(b))
        return struct.unpack(self.E + fmt, b)[0] if fmt else default

    def ref(self, o: int, name: str) -> int:
        b = self.raw(o, name)
        return struct.unpack(self.E + "I", b[:4])[0] if len(b) >= 4 else 0

    def refs(self, o: int, name: str) -> List[int]:
        b = self.raw(o, name)
        if len(b) < 2:
            return []
        cnt = struct.unpack(self.E + "H", b[:2])[0]
        cnt = min(cnt, (len(b) - 2) // 4)
        return list(struct.unpack(self.E + "I" * cnt, b[2:2 + 4 * cnt]))

    def string(self, o: int, name: str) -> str:
        b = self.raw(o, name).split(b"\0", 1)[0]
        try:
            return b.decode("utf-8")
        except UnicodeDecodeError:
            return b.decode("mac_roman", errors="replace")

    def rational(self, o: int, name: str) -> Optional[Fraction]:
        b = self.raw(o, name)
        if len(b) < 8:
            return None
        num, den = struct.unpack(self.E + "ii", b[:8])
        return Fraction(num, den) if den else None

    def uid(self, o: int, name: str) -> bytes:
        return self.raw(o, name)[:12]

    def kind(self, seg: int) -> str:
        return self.string(self.ref(seg, "OMFI:CPNT:DataKind"), "OMFI:DDEF:DataKindID").lower()


def uid_text(b: bytes) -> str:
    return "omf:" + b.hex() if b else ""


def _is_zero(b: bytes) -> bool:
    return not b or not any(b)


class _Reader:
    def __init__(self, path: str, media_dirs: Optional[List[str]] = None):
        self.f = OMF(path)
        self.path = path
        self.media_dirs = [os.path.dirname(os.path.abspath(path))] + list(media_dirs or [])
        self.warnings: List[str] = []
        f = self.f
        self.mobs: Dict[bytes, int] = {}
        self.media_data: Dict[bytes, int] = {}
        for o, ps in f.props.items():
            if "OMFI:MOBJ:MobID" in ps:
                self.mobs[f.uid(o, "OMFI:MOBJ:MobID")] = o
            for k in ps:
                if k == "OMFI:MDAT:MobID" or (k.endswith(":MobID") and k not in ("OMFI:MOBJ:MobID", "OMFI:SCLP:MobID")):
                    self.media_data[f.raw(o, k)[:12]] = o
        self.sources: Dict[str, FragmentSource] = {}
        self._media_cache: Dict[bytes, Optional[Media]] = {}

    # ------------------------------------------------------------ helpers
    def slots(self, mob: int) -> List[int]:
        return self.f.refs(mob, "OMFI:MOBJ:Slots")

    def track_id(self, slot: int) -> int:
        return self.f.int(self.f.ref(slot, "OMFI:MSLT:TrackDesc"), "OMFI:TRKD:TrackID")

    def edit_rate(self, slot: int) -> Fraction:
        return self.f.rational(slot, "OMFI:MSLT:EditRate") or Fraction(48000)

    def find_slot(self, mob: int, track: int) -> Optional[int]:
        slots = self.slots(mob)
        for s in slots:
            if self.track_id(s) == track:
                return s
        sound = [s for s in slots if "sound" in self.f.kind(self.f.ref(s, "OMFI:MSLT:Segment"))]
        if track and track <= len(sound):
            return sound[track - 1]
        return sound[0] if sound else (slots[0] if slots else None)

    def timecode_of(self, mob: int) -> Optional[Tuple[Fraction, Rate]]:
        """(start seconds, rate) from a mob's timecode slot, if it has one."""
        f = self.f
        for s in self.slots(mob):
            seg = f.ref(s, "OMFI:MSLT:Segment")
            comps = f.refs(seg, "OMFI:SEQU:Components") if f.cls(seg) == "SEQU" else [seg]
            for c in comps:
                if f.cls(c) == "TCCP":
                    fps = f.int(c, "OMFI:TCCP:FPS") or 30
                    start = f.int(c, "OMFI:TCCP:Start")
                    drop = bool(f.int(c, "OMFI:TCCP:Flags") & 1) or bool(f.int(c, "OMFI:TCCP:Drop"))
                    er = self.edit_rate(s)
                    rate = Rate.from_any(er if abs(float(er) - fps) < 1 else fps, drop)
                    if rate.nominal != fps:
                        rate = Rate.from_nominal(fps, ntsc=False, drop=drop)
                    return Fraction(start) / rate.actual, rate
        return None

    def component_at(self, seg: int, pos: int) -> Tuple[Optional[int], int]:
        """The source clip inside `seg` playing at `pos` (edit units), and the
        offset into it."""
        f = self.f
        scopes: tuple = ()
        for _ in range(24):
            c = f.cls(seg)
            if c == "SCLP":
                return seg, pos
            if c == "SEQU":
                at = 0
                found = None
                for comp in f.refs(seg, "OMFI:SEQU:Components"):
                    length = f.int(comp, "OMFI:CPNT:Length")
                    if f.cls(comp) == "TRAN":
                        at -= length
                        continue
                    if at <= pos < at + length or (length == 0 and pos == at):
                        found = (comp, pos - at)
                        break
                    at += length
                if not found:
                    return None, 0
                seg, pos = found
                continue
            if c == "NEST":
                inner = f.refs(seg, "OMFI:NEST:Slots")
                if not inner:
                    return None, 0
                scopes = scopes + ((tuple(inner), len(inner) - 1),)
                seg = inner[-1]
                continue
            if c == "SREF":
                target = self.resolve_sref(seg, scopes)
                if not target:
                    return None, 0
                seg, scopes = target
                continue
            if c == "SLCT":
                seg = f.ref(seg, "OMFI:SLCT:Selected")
                continue
            if c == "MGRP":
                ch = f.refs(seg, "OMFI:MGRP:Choices")
                seg = ch[0] if ch else 0
                continue
            if c == "EFFE":
                seg = self.effect_input(seg) or 0
                continue
            return None, 0
        return None, 0

    def effect_input(self, effe: int) -> Optional[int]:
        f = self.f
        slots = f.refs(effe, "OMFI:EFFE:EffectSlots")
        for s in slots:
            if f.int(s, "OMFI:ESLT:ArgID") == -1:
                return f.ref(s, "OMFI:ESLT:ArgValue")
        for s in slots:
            v = f.ref(s, "OMFI:ESLT:ArgValue")
            if f.cls(v) in ("SCLP", "SEQU", "NEST", "EFFE", "SLCT", "SREF"):
                return v
        return None

    def effect_gain(self, effe: int) -> Optional[float]:
        f = self.f
        kind = f.string(f.ref(effe, "OMFI:EFFE:EffectKind"), "OMFI:EDEF:EffectID").lower()
        if "gain" not in kind:
            return None
        for s in f.refs(effe, "OMFI:EFFE:EffectSlots"):
            if f.int(s, "OMFI:ESLT:ArgID") == 1:
                v = f.ref(s, "OMFI:ESLT:ArgValue")
                if f.cls(v) == "CVAL":
                    b = f.raw(v, "OMFI:CVAL:Value")
                    if len(b) >= 8:
                        num, den = struct.unpack(f.E + "ii", b[:8])
                        lin = num / den if den else 0
                    elif len(b) == 4:
                        lin = struct.unpack(f.E + "i", b)[0] / 65536.0
                    else:
                        return None
                    return round(20 * math.log10(lin), 2) if lin > 0 else -144.0
        return None

    # ------------------------------------------------------------ media
    def media_for(self, mob: int, uid: bytes) -> Optional[Media]:
        if uid in self._media_cache:
            return self._media_cache[uid]
        f = self.f
        m = None
        name = f.string(mob, "OMFI:MOBJ:Name") or "audio"
        desc = f.ref(mob, "OMFI:SMOB:MediaDescription")
        if uid in self.media_data:
            md = self.media_data[uid]
            key = next((k for k in f.props[md] if k.endswith(":AudioData")), None) or \
                next((k for k in f.props[md] if k.endswith(":Data")), None)
            if key:
                try:
                    src = self._embedded_source(md, key, desc)
                    skey = "omf:%d" % md
                    self.sources[skey] = src
                    m = Media("embedded", name, self.path, skey, src.channels, src.sample_rate,
                              Fraction(src.frames, src.sample_rate))
                except AudioError as e:
                    self.warnings.append("%s: %s" % (name, e))
        elif desc:
            paths = self.locators(desc)
            if paths or f.cls(desc) in ("WAVD", "AIFD"):
                found = resolve_media_path(paths, name, self.media_dirs)
                rate = f.rational(desc, "OMFI:MDFL:SampleRate")
                sr = int(rate) if rate and rate > 1000 else 48000
                m = Media("file" if found else "missing", name, found or (paths[0] if paths else ""), "",
                          1, sr)
        self._media_cache[uid] = m
        return m

    def _embedded_source(self, md: int, key: str, desc: int) -> FragmentSource:
        f = self.f
        ranges = f.file_ranges(md, key)
        if not ranges:
            raise AudioError("embedded media has no data")
        head = bytes(f.data[ranges[0][0]:ranges[0][0] + min(ranges[0][1], 1 << 16)])
        if head[:4] in (b"RIFF", b"RF64", b"FORM"):
            info = parse_header(head, ranges[0][1])
            skip = info["data_at"]
            frags = _trim_front(ranges, skip, info["data_len"])
        else:
            summary = f.raw(desc, "OMFI:WAVD:Summary") or f.raw(desc, "OMFI:AIFD:Summary")
            if summary[:4] not in (b"RIFF", b"FORM"):
                raise AudioError("embedded media has no readable header")
            info = parse_header(summary + b"\0" * 64)
            frags = ranges
        return FragmentSource(self.path, frags, info["channels"], info["width"], info["sample_rate"],
                              info["big_endian"], info["is_float"])

    def locators(self, desc: int) -> List[str]:
        f = self.f
        locs = f.refs(desc, "OMFI:MDES:Locator") or ([f.ref(desc, "OMFI:MDES:Locator")] if f.has(desc, "OMFI:MDES:Locator") else [])
        out = []
        for loc in locs:
            for k in ("OMFI:NETL:URLString", "OMFI:UNXL:PathName", "OMFI:DOSL:PathName", "OMFI:MACL:PathName",
                      "OMFI:MACL:FileName", "OMFI:TXTL:Name", "OMFI:WINL:PathName"):
                v = f.string(loc, k)
                if v:
                    out.append(v)
        return out

    # ------------------------------------------------------------ tracing
    def trace(self, uid: bytes, track: int, units: int, carry: Fraction = Fraction(0)):
        """Follow a source clip down the mob chain. Returns a list of links:
        (mob object, uid, seconds into that mob's slot)."""
        chain = []
        f = self.f
        for _ in range(12):
            mob = self.mobs.get(uid)
            if mob is None:
                break
            slot = self.find_slot(mob, track)
            if slot is None:
                chain.append((mob, uid, Fraction(units) / 48000 + carry))
                break
            rate = self.edit_rate(slot)
            origin = f.int(f.ref(slot, "OMFI:MSLT:TrackDesc"), "OMFI:TRKD:Origin")
            pos = Fraction(units) + carry * rate
            chain.append((mob, uid, pos / rate))
            seg = f.ref(slot, "OMFI:MSLT:Segment")
            clip, off = self.component_at(seg, int(math.floor(pos)) + origin)
            if clip is None:
                break
            nxt = f.uid(clip, "OMFI:SCLP:SourceID")
            if _is_zero(nxt):
                break
            frac = pos - math.floor(pos)
            uid, track = nxt, f.int(clip, "OMFI:SCLP:SourceTrackID")
            units = f.int(clip, "OMFI:SCLP:StartTime")
            carry = (Fraction(off) + frac) / rate
        return chain

    # ------------------------------------------------------------ timeline
    def walk(self, seg: int, pos: int, gain: Optional[float], out: list, scopes: tuple = ()):
        """Collect (clip, position, length, gain) for every source clip in a segment.

        `scopes` tracks nested scopes (NEST) so scope references (SREF) can be
        followed: exporters such as Media 100 / Premiere wrap every clip as
        NEST[clip, gain/pan effect -> SREF back to the clip]."""
        f = self.f
        c = f.cls(seg)
        length = f.int(seg, "OMFI:CPNT:Length")
        if c == "SCLP":
            if not _is_zero(f.uid(seg, "OMFI:SCLP:SourceID")) and length > 0:
                out.append((seg, pos, length, gain))
        elif c == "SEQU":
            at = pos
            for comp in f.refs(seg, "OMFI:SEQU:Components"):
                clen = f.int(comp, "OMFI:CPNT:Length")
                if f.cls(comp) == "TRAN":
                    at -= clen
                    continue
                self.walk(comp, at, gain, out, scopes)
                at += clen
        elif c == "EFFE":
            g = self.effect_gain(seg)
            inner = self.effect_input(seg)
            if inner:
                self.walk(inner, pos, (gain or 0) + g if g is not None else gain, out, scopes)
        elif c == "NEST":
            inner = f.refs(seg, "OMFI:NEST:Slots")
            if inner:  # a nested scope's value is its last slot
                self.walk(inner[-1], pos, gain, out, scopes + ((tuple(inner), len(inner) - 1),))
        elif c == "SREF":
            target = self.resolve_sref(seg, scopes)
            if target:
                self.walk(target[0], pos, gain, out, target[1])
        elif c == "SLCT":
            self.walk(f.ref(seg, "OMFI:SLCT:Selected"), pos, gain, out, scopes)
        elif c == "MGRP":
            ch = f.refs(seg, "OMFI:MGRP:Choices")
            if ch:
                self.walk(ch[0], pos, gain, out, scopes)

    def resolve_sref(self, sref: int, scopes: tuple):
        """The segment a scope reference points at, and the scopes to walk it in.
        RelativeScope 0 is the innermost NEST; RelativeSlot counts back from the
        slot holding the reference."""
        f = self.f
        rs = f.int(sref, "OMFI:SREF:RelativeScope")
        rslot = f.int(sref, "OMFI:SREF:RelativeSlot")
        if rs < 0 or rs >= len(scopes):
            return None
        slots, idx = scopes[len(scopes) - 1 - rs]
        j = idx - rslot
        if not 0 <= j < len(slots) or j == idx:
            return None
        outer = scopes[:len(scopes) - 1 - rs] + ((slots, j),)
        return slots[j], outer

    def pick_composition(self) -> int:
        f = self.f
        comps = [o for o in self.mobs.values() if f.cls(o) == "CMOB"]
        if not comps:
            raise OMFError("the OMF holds no composition (sequence)")
        used = set()
        for o in f.props:
            if f.cls(o) == "SCLP":
                used.add(f.uid(o, "OMFI:SCLP:SourceID"))
        top = [c for c in comps if f.uid(c, "OMFI:MOBJ:MobID") not in used] or comps

        def size(c):
            n = 0
            for s in self.slots(c):
                seg = f.ref(s, "OMFI:MSLT:Segment")
                if "sound" in f.kind(seg):
                    n += len(f.refs(seg, "OMFI:SEQU:Components")) or 1
            return n
        top.sort(key=size, reverse=True)
        if len(top) > 1:
            self.warnings.append("OMF has %d sequences; using '%s'" % (
                len(top), f.string(top[0], "OMFI:MOBJ:Name") or "untitled"))
        return top[0]

    def read(self) -> Timeline:
        f = self.f
        comp = self.pick_composition()
        tl = Timeline(self.path, "OMF", f.string(comp, "OMFI:MOBJ:Name") or os.path.basename(self.path))
        tc = self.timecode_of(comp)
        if tc:
            tl.start, tl.rate = tc
            tl.has_timecode = True
        else:
            # frame rate guess from a picture slot, else default
            for s in self.slots(comp):
                if "picture" in f.kind(f.ref(s, "OMFI:MSLT:Segment")):
                    tl.rate = Rate.from_any(self.edit_rate(s))
                    break
            tl.warnings.append("no timecode track; timeline starts at 00:00:00:00")
        rates = []
        idx = 0
        for slot in self.slots(comp):
            seg = f.ref(slot, "OMFI:MSLT:Segment")
            kind = f.kind(seg)
            if "sound" not in kind:
                continue
            idx += 1
            trkd = f.ref(slot, "OMFI:MSLT:TrackDesc")
            tname = f.string(trkd, "OMFI:TRKD:TrackName") or "A%d" % idx
            tl.tracks.append(tname)
            rate = self.edit_rate(slot)
            rates.append(rate)
            origin = f.int(trkd, "OMFI:TRKD:Origin")
            clips: list = []
            self.walk(seg, 0, None, clips)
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

    def make_event(self, tl: Timeline, tname: str, idx: int, clip: int, pos: Fraction, length: int,
                   rate: Fraction, gain: Optional[float]) -> Event:
        f = self.f
        rec_in = tl.start + pos / rate
        rec_out = rec_in + Fraction(length) / rate
        uid = f.uid(clip, "OMFI:SCLP:SourceID")
        chain = self.trace(uid, f.int(clip, "OMFI:SCLP:SourceTrackID"), f.int(clip, "OMFI:SCLP:StartTime"))
        media = None
        media_in = Fraction(0)
        channel = 1
        for mob, muid, t in chain:
            if f.cls(mob) == "SMOB" or muid in self.media_data:
                m = self.media_for(mob, muid)
                if m:
                    media, media_in = m, t
                    if m.channels > 1:
                        slots = [s for s in self.slots(mob)
                                 if "sound" in f.kind(f.ref(s, "OMFI:MSLT:Segment"))]
                        tid = f.int(clip, "OMFI:SCLP:SourceTrackID")
                        ids = [self.track_id(s) for s in slots]
                        channel = ids.index(tid) + 1 if tid in ids else 1
                    break
        name = f.string(clip, "OMFI:CPNT:Name")
        if not name and chain:
            name = f.string(chain[0][0], "OMFI:MOBJ:Name")
        deep_mob, deep_uid, deep_t = chain[-1] if chain else (0, uid, Fraction(0))
        src_name = f.string(deep_mob, "OMFI:MOBJ:Name") if deep_mob else ""
        if not src_name and media:
            src_name = media.name
        src_tc = src_rate = None
        if deep_mob:
            tcs = self.timecode_of(deep_mob)
            if tcs:
                src_tc, src_rate = tcs[0] + deep_t, tcs[1]
        return Event(tname, idx, name or src_name or "clip", rec_in, rec_out, uid_text(deep_uid),
                     src_name, deep_t, media, media_in, channel, gain, src_tc, src_rate)


def _trim_front(ranges: List[Tuple[int, int]], skip: int, length: int) -> List[Tuple[int, int]]:
    out = []
    for off, n in ranges:
        if skip >= n:
            skip -= n
            continue
        off, n = off + skip, n - skip
        skip = 0
        take = min(n, length)
        if take > 0:
            out.append((off, take))
            length -= take
        if length <= 0:
            break
    return out


def resolve_media_path(paths: List[str], name: str, dirs: List[str]) -> str:
    """Find a linked media file: the stored path, else its file name (or the
    clip name) in the container's folder and the usual media subfolders."""
    cands = []
    for p in paths:
        p2 = p
        if p2.startswith("file://"):
            from urllib.parse import unquote, urlparse
            p2 = unquote(urlparse(p2).path)
        if ":" in p2 and not p2.startswith("/") and "\\" not in p2:  # classic Mac path Volume:Folder:file
            p2 = "/Volumes/" + p2.replace(":", "/")
        cands.append(p2)
    for c in cands:
        if os.path.isfile(c):
            return c
    base = [os.path.basename(c.replace("\\", "/")) for c in cands] + [name, name + ".wav", name + ".aif"]
    for d in dirs:
        for sub in ("", "Audio Files", "Media Files", "OMFI MediaFiles", "media"):
            folder = os.path.join(d, sub)
            if not os.path.isdir(folder):
                continue
            for b in base:
                if b:
                    p = os.path.join(folder, b)
                    if os.path.isfile(p):
                        return p
    return ""


def read_omf(path: str, media_dirs: Optional[List[str]] = None) -> Tuple[Timeline, Dict[str, FragmentSource]]:
    r = _Reader(path, media_dirs)
    tl = r.read()
    return tl, r.sources
