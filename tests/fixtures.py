"""Build test OMF and AAF files (old cut / new cut) from synthetic audio.

The OMF writer here is deliberately independent of the reader: it lays the
file out the way OMF 2 exporters do (values first, then a TOC in fixed-size
buffers, then the 24-byte Bento label).
"""
from __future__ import annotations

import math
import os
import struct
import sys
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from spotdiff.vendor import aaf2  # noqa: E402

SR = 48000
FPS = Fraction(24000, 1001)
TC_START_FRAMES = 3600 * 24  # 01:00:00:00 at nominal 24


def frames(n: int) -> Fraction:
    return Fraction(n) / FPS


SOURCES = {  # name: (seconds, frequency, bwf start seconds since midnight)
    "VO_line1": (6, 220.0, 3600 * 10),
    "VO_line2": (5, 330.0, 3600 * 10 + 60),
    "SFX_whoosh": (2, 880.0, 0),
    "SFX_hit": (1, 1320.0, 0),
    "SFX_door": (2, 660.0, 0),
    "MX_bed": (40, 110.0, 0),
}

CUT = -12  # frames removed from the picture around 01:00:07:00


def scenario(version: int):
    """tracks -> list of (source, rec_offset_seconds, src_in_seconds, length_seconds, gain_db)"""
    s = frames(CUT)  # negative shift
    if version == 1:
        return [
            ("DIA", [("VO_line1", frames(48), Fraction(1, 2), Fraction(4), None),
                     ("VO_line2", frames(192), Fraction(0), Fraction(9, 2), None)]),
            ("SFX", [("SFX_whoosh", frames(144), Fraction(0), Fraction(3, 2), None),
                     ("SFX_hit", frames(288), Fraction(0), Fraction(1), None)]),
            ("MX", [("MX_bed", Fraction(0), Fraction(0), Fraction(20), None)]),
        ]
    return [
        ("DIA", [("VO_line1", frames(48), Fraction(1, 2), Fraction(7, 2), None),
                 ("VO_line2", frames(192) + s, Fraction(0), Fraction(9, 2), Fraction(3))]),
        ("SFX", [("SFX_door", frames(156), Fraction(0), Fraction(3, 2), None),
                 ("SFX_hit", frames(288) + s, Fraction(0), Fraction(1), None)]),
        ("MX", [("MX_bed", Fraction(0), Fraction(0), Fraction(7), None),
                ("MX_bed", Fraction(7), Fraction(7) - s, Fraction(13) + s, None)]),
    ]


# ------------------------------------------------------------------ audio

def make_wav(path: str, seconds: float, freq: float, time_ref: int = 0, bits: int = 24):
    n = int(seconds * SR)
    width = bits // 8
    data = bytearray()
    seed = int(freq * 7919) & 0xFFFFFFFF
    peak = 2 ** (bits - 1) - 1
    for i in range(n):
        seed = (seed * 1664525 + 1013904223) & 0xFFFFFFFF  # noise so every offset is unique
        v = int((0.2 * math.sin(2 * math.pi * freq * i / SR) + 0.05 * (seed / 2 ** 31 - 1)) * peak)
        data += v.to_bytes(width, "little", signed=True)
    fmt = struct.pack("<HHIIHH", 1, 1, SR, SR * width, width, bits)
    bext = b"\0" * 338 + struct.pack("<II", time_ref & 0xFFFFFFFF, time_ref >> 32) + b"\0" * 256
    body = b"WAVE" + b"bext" + struct.pack("<I", len(bext)) + bext + b"fmt " + struct.pack("<I", 16) + fmt + \
        b"data" + struct.pack("<I", len(data)) + bytes(data)
    with open(path, "wb") as fh:
        fh.write(b"RIFF" + struct.pack("<I", len(body)) + body)


def make_sources(folder: str):
    os.makedirs(folder, exist_ok=True)
    for name, (sec, freq, tc) in SOURCES.items():
        p = os.path.join(folder, name + ".wav")
        if not os.path.exists(p):
            make_wav(p, sec, freq, int(tc * SR))


_PCM = {}


def _convert(pcm24: bytes, bits: int, scale: float = 1.0) -> bytes:
    """24-bit little-endian PCM to `bits`, rounding (as an exporter would)."""
    if bits == 24 and scale == 1.0:
        return pcm24
    out = bytearray()
    for i in range(0, len(pcm24) - 2, 3):
        v = int.from_bytes(pcm24[i:i + 3], "little", signed=True)
        v = int(round(v * scale))
        if bits == 16:
            v = max(-32768, min(32767, int(round(v / 256.0))))
            out += v.to_bytes(2, "little", signed=True)
        else:
            v = max(-(1 << 23), min((1 << 23) - 1, v))
            out += v.to_bytes(3, "little", signed=True)
    return bytes(out)


def fixtures_pcm(media: str, name: str) -> bytes:
    if name not in _PCM:
        _PCM[name] = pcm_of(os.path.join(media, name + ".wav"))
    return _PCM[name]


def pcm_of(path: str) -> bytes:
    with open(path, "rb") as fh:
        b = fh.read()
    i = b.index(b"data")
    n = struct.unpack("<I", b[i + 4:i + 8])[0]
    return b[i + 8:i + 8 + n]


# ------------------------------------------------------------------ AAF

def make_aaf(path: str, version: int, media: str, comp_rate=FPS):
    if os.path.exists(path):
        os.remove(path)
    with aaf2.open(path, "w") as f:
        masters = {}
        for name in SOURCES:
            mm = f.create.MasterMob(name)
            f.content.mobs.append(mm)
            mm.import_audio_essence(os.path.join(media, name + ".wav"), SR)
            masters[name] = mm
        comp = f.create.CompositionMob("Spot_v%d" % version)
        comp.usage = "Usage_TopLevel"
        f.content.mobs.append(comp)
        tc = comp.create_timeline_slot(edit_rate=FPS)
        tc.segment = f.create.Timecode(24, False)
        tc.segment.start = TC_START_FRAMES
        tc.segment.length = int(60 * 24)
        for tname, clips in scenario(version):
            slot = comp.create_empty_sequence_slot(comp_rate, media_kind="sound")
            slot.name = tname
            seq = slot.segment
            pos = Fraction(0)
            for src, rec, sin, length, gain in clips:
                gap = int(round((rec - pos) * comp_rate))
                if gap > 0:
                    seq.components.append(f.create.Filler("sound", gap))
                clen = int(round(length * comp_rate))
                clip = masters[src].create_source_clip(slot_id=1, start=int(round(sin * SR)), length=clen,
                                                       media_kind="sound")
                # master slot is at SR; clip length lives in the composition's rate
                if gain is not None:
                    _gain_defs(f)
                    op = f.create.OperationGroup("Mono Audio Gain", clen, "sound")
                    amp = Fraction(10 ** (float(gain) / 20)).limit_denominator(100000)
                    op.parameters.append(f.create.ConstantValue("Amplitude", amp))
                    op.segments.append(clip)
                    seq.components.append(op)
                else:
                    seq.components.append(clip)
                pos = Fraction(int(round(rec * comp_rate)) + clen) / comp_rate
    return path


def _gain_defs(f):
    from spotdiff.vendor.aaf2.auid import AUID
    d = f.dictionary
    try:
        d.lookup_operationdef("Mono Audio Gain")
        return
    except Exception:
        pass
    op = f.create.OperationDef(AUID("9d2ea893-0968-11d3-8a38-0050040ef7d2"), "Mono Audio Gain")
    d.register_def(op)
    op.media_kind = "sound"
    op["NumberInputs"].value = 1
    p = f.create.ParameterDef(AUID("e4962320-2267-11d3-8a4c-0050040ef7d2"), "Amplitude", "level", "Rational")
    d.register_def(p)


# ------------------------------------------------------------------ OMF

class BentoWriter:
    def __init__(self, block_kb=1, v1=False):
        self.v1 = v1
        self.objects = {}
        self.next_id = 0x10000
        self.names = {}
        self.block = block_kb * 1024
        self.block_kb = block_kb

    def new(self):
        self.next_id += 1
        self.objects[self.next_id] = []
        return self.next_id

    def put(self, o, prop, typ, value, split=False):
        self.objects[o].append((prop, typ, value, split))

    def _name(self, kind, text):
        if (kind, text) not in self.names:
            o = self.new()
            self.names[(kind, text)] = o
        return self.names[(kind, text)]

    def build(self) -> bytes:
        for o in list(self.objects):
            for prop, typ, _, _ in list(self.objects[o]):
                self._name(24, prop)
                self._name(23, typ)
        data = bytearray(b"OMF test container\0\0")
        entries = []  # (obj, prop, type, frags)
        named = {v: k for k, v in self.names.items()}
        for o in sorted(self.objects):
            vals = []
            if o in named:
                kind, text = named[o]
                vals.append((kind, 21, text.encode("latin-1") + b"\0", False))
            for prop, typ, v, split in self.objects[o]:
                vals.append((self.names[(24, prop)], self.names[(23, typ)], v, split))
            for p, t, v, split in vals:
                if len(v) <= 4:
                    entries.append((o, p, t, [bytes(v)]))
                else:
                    if split and len(v) > 64:
                        half = (len(v) // 2) & ~1
                        a = len(data)
                        data += v[:half]
                        data += b"PAD!"  # a gap between the fragments
                        b = len(data)
                        data += v[half:]
                        entries.append((o, p, t, [(a, half), (b, len(v) - half)]))
                    else:
                        entries.append((o, p, t, [(len(data), len(v))]))
                        data += v
                    if len(data) % 2:
                        data.append(0)
        if self.v1:  # Bento 1.0d4: fixed 24-byte entries
            toc = bytearray()
            for o, p, t, frags in entries:
                for i, fr in enumerate(frags):
                    cont = 2 if i else 0
                    if isinstance(fr, bytes):
                        toc += struct.pack("<III", o, p, t) + fr.ljust(4, b"\0") + struct.pack("<IHH", len(fr), 0, 1 | cont)
                    else:
                        toc += struct.pack("<IIIIIHH", o, p, t, fr[0], fr[1], 0, cont)
            toc_at = len(data)
            label = bytes.fromhex("a4434da5486472d7") + struct.pack("<HHHHII", 0, 0, 1, 0, toc_at, len(toc))
            return bytes(data) + bytes(toc) + label
        toc = bytearray()

        def emit(chunk: bytes):
            used = len(toc) % self.block
            if used + len(chunk) > self.block:
                toc.append(24)
                toc.extend(b"\0" * (self.block - len(toc) % self.block))
            toc.extend(chunk)

        cur = None
        for o, p, t, frags in entries:
            if cur is None or cur[0] != o:
                emit(bytes([1]) + struct.pack("<III", o, p, t))
            elif cur[1] != p:
                emit(bytes([2]) + struct.pack("<II", p, t))
            elif cur[2] != t:
                emit(bytes([3]) + struct.pack("<I", t))
            cur = (o, p, t)
            for i, fr in enumerate(frags):
                if isinstance(fr, bytes):
                    emit(bytes([9 + len(fr)]) + fr.ljust(4, b"\0") if fr else bytes([9]))
                else:
                    emit(bytes([5 if i == 0 else 6]) + struct.pack("<II", *fr))
        toc_at = len(data)
        out = bytes(data) + bytes(toc)
        label = bytes.fromhex("a4434da5486472d7") + struct.pack("<HHHHII", 0, self.block_kb, 2, 1, toc_at, len(toc))
        return out + label


def _uid(n: int) -> bytes:
    return struct.pack("<III", 0x2A, 0x1000 + n, n)


def make_omf(path: str, version: int, media: str, embed_header: bool = True, block_kb: int = 1, bento_v1: bool = False,
             consolidate: bool = False, nest: bool = False, bits: int = 24, handle: float = 1.0,
             tweak: str = ""):
    """consolidate=True mimics a re-export that consolidates media with 1 s
    handles: every clip gets its own trimmed embedded file, new mob IDs, a
    numbered name, and no link back to the original recording."""
    w = BentoWriter(block_kb, bento_v1)
    R = lambda num, den=1: struct.pack("<ii", num, den)  # noqa: E731
    I32 = lambda v: struct.pack("<i", v)  # noqa: E731
    I16 = lambda v: struct.pack("<h", v)  # noqa: E731
    ref = lambda o: struct.pack("<I", o)  # noqa: E731
    arr = lambda objs: struct.pack("<H", len(objs)) + b"".join(struct.pack("<I", o) for o in objs)  # noqa: E731
    s = lambda t: t.encode("utf-8") + b"\0"  # noqa: E731

    def obj(cls):
        o = w.new()
        w.put(o, "OMFI:OOBJ:ObjClass", "omfi:ClassID", cls.encode())
        return o

    ddef = {}
    for k in ("Sound", "Timecode", "Picture"):
        d = obj("DDEF")
        w.put(d, "OMFI:DDEF:DataKindID", "omfi:UniqueName", s("omfi:data:" + k))
        ddef[k] = d

    def trkd(tid, name="", origin=0):
        t = obj("TRKD")
        w.put(t, "OMFI:TRKD:TrackID", "omfi:Int16", I16(tid))
        w.put(t, "OMFI:TRKD:Origin", "omfi:Position32", I32(origin))
        if name:
            w.put(t, "OMFI:TRKD:TrackName", "omfi:String", s(name))
        return t

    def mslt(seg, rate, tid, name=""):
        m = obj("MSLT")
        w.put(m, "OMFI:MSLT:Segment", "omfi:ObjRef", ref(seg))
        w.put(m, "OMFI:MSLT:EditRate", "omfi:Rational", R(*rate))
        w.put(m, "OMFI:MSLT:TrackDesc", "omfi:ObjRef", ref(trkd(tid, name)))
        return m

    def cpnt(cls, kind, length):
        c = obj(cls)
        w.put(c, "OMFI:CPNT:DataKind", "omfi:ObjRef", ref(ddef[kind]))
        w.put(c, "OMFI:CPNT:Length", "omfi:Length32", I32(length))
        return c

    def sclp(uid, track, start, length):
        c = cpnt("SCLP", "Sound", length)
        w.put(c, "OMFI:SCLP:SourceID", "omfi:UID", uid)
        w.put(c, "OMFI:SCLP:SourceTrackID", "omfi:Int16", I16(track))
        w.put(c, "OMFI:SCLP:StartTime", "omfi:Position32", I32(start))
        return c

    def tccp(start, length, fps=24):
        c = cpnt("TCCP", "Timecode", length)
        w.put(c, "OMFI:TCCP:Start", "omfi:Position32", I32(start))
        w.put(c, "OMFI:TCCP:FPS", "omfi:UInt16", I16(fps))
        w.put(c, "OMFI:TCCP:Flags", "omfi:Int32", I32(0))
        return c

    mobs = []
    media_objs = []
    masters = {}
    for n, (name, (sec, _, tcsec)) in enumerate(SOURCES.items(), 1):
        nsamp = sec * SR
        # tape mob (the original recording, with its own timecode)
        tape_uid = _uid(100 + n)
        tape = obj("SMOB")
        w.put(tape, "OMFI:MOBJ:MobID", "omfi:UID", tape_uid)
        w.put(tape, "OMFI:MOBJ:Name", "omfi:String", s(name))
        mdtp = obj("MDTP")
        w.put(tape, "OMFI:SMOB:MediaDescription", "omfi:ObjRef", ref(mdtp))
        zero = sclp(b"\0" * 12, 0, 0, nsamp * 4)
        tcs = tccp(int(tcsec * 24), sec * 24 * 4)
        w.put(tape, "OMFI:MOBJ:Slots", "omfi:ObjRefArray", arr([mslt(zero, (SR, 1), 1), mslt(tcs, (24, 1), 2)]))
        # file mob, embedded media, cut from the tape at 0
        file_uid = _uid(200 + n + version * 1000)  # exporter renumbers file mobs per export
        fm = obj("SMOB")
        w.put(fm, "OMFI:MOBJ:MobID", "omfi:UID", file_uid)
        w.put(fm, "OMFI:MOBJ:Name", "omfi:String", s(name + ".wav"))
        wavd = obj("WAVD")
        src_path = os.path.join(media, name + ".wav")
        with open(src_path, "rb") as fh:
            whole = fh.read()
        pcm = pcm_of(src_path)
        hdr = struct.pack("<4sI4s", b"RIFF", 36 + len(pcm), b"WAVE") + b"fmt " + struct.pack("<I", 16) + \
            struct.pack("<HHIIHH", 1, 1, SR, SR * 3, 3, 24) + b"data" + struct.pack("<I", len(pcm))
        w.put(wavd, "OMFI:WAVD:Summary", "omfi:DataValue", hdr)
        w.put(wavd, "OMFI:MDFL:SampleRate", "omfi:Rational", R(SR))
        w.put(wavd, "OMFI:MDFL:Length", "omfi:Length32", I32(nsamp))
        w.put(fm, "OMFI:SMOB:MediaDescription", "omfi:ObjRef", ref(wavd))
        w.put(fm, "OMFI:MOBJ:Slots", "omfi:ObjRefArray", arr([mslt(sclp(tape_uid, 1, 0, nsamp), (SR, 1), 1)]))
        md = obj("WAVE")
        w.put(md, "OMFI:MDAT:MobID", "omfi:UID", file_uid)
        w.put(md, "OMFI:WAVE:AudioData", "omfi:DataValue", whole if embed_header else pcm, split=True)
        media_objs.append(md)
        # master mob
        mm_uid = _uid(300 + n + version * 1000)
        mm = obj("MMOB")
        w.put(mm, "OMFI:MOBJ:MobID", "omfi:UID", mm_uid)
        w.put(mm, "OMFI:MOBJ:Name", "omfi:String", s(name))
        w.put(mm, "OMFI:MOBJ:Slots", "omfi:ObjRefArray", arr([mslt(sclp(file_uid, 1, 0, nsamp), (SR, 1), 1)]))
        masters[name] = mm_uid
        mobs += [tape, fm, mm]

    counter = [version * 100]
    comp = obj("CMOB")
    w.put(comp, "OMFI:MOBJ:MobID", "omfi:UID", _uid(9000 + version))
    w.put(comp, "OMFI:MOBJ:Name", "omfi:String", s("Spot_v%d" % version))
    slots = [mslt(tccp(TC_START_FRAMES, 60 * 24), (24000, 1001), 0, "TC1")]
    for tid, (tname, clips) in enumerate(scenario(version), 1):
        comps = []
        pos = 0
        for src, rec, sin, length, gain in clips:
            at = int(round(rec * SR))
            if at > pos:
                comps.append(cpnt("FILL", "Sound", at - pos))
            clen = int(round(length * SR))
            if consolidate:
                counter[0] += 1
                hs = int(handle * SR)
                lo = max(0, int(round(sin * SR)) - hs)
                hi = min(SOURCES[src][0] * SR, int(round(sin * SR)) + clen + hs)
                pcm = _convert(fixtures_pcm(media, src)[lo * 3:hi * 3], bits, 1.01 if src == tweak else 1.0)
                width = bits // 8
                cname = "%s_%d" % (src, counter[0])
                fuid = _uid(5000 + counter[0] + version * 1000)
                fm = obj("SMOB")
                w.put(fm, "OMFI:MOBJ:MobID", "omfi:UID", fuid)
                w.put(fm, "OMFI:MOBJ:Name", "omfi:String", s(cname + ".wav"))
                wavd = obj("WAVD")
                hdr = struct.pack("<4sI4s", b"RIFF", 36 + len(pcm), b"WAVE") + b"fmt " + struct.pack("<I", 16) + \
                    struct.pack("<HHIIHH", 1, 1, SR, SR * width, width, bits) + b"data" + struct.pack("<I", len(pcm))
                w.put(wavd, "OMFI:WAVD:Summary", "omfi:DataValue", hdr)
                w.put(wavd, "OMFI:MDFL:SampleRate", "omfi:Rational", R(SR))
                w.put(fm, "OMFI:SMOB:MediaDescription", "omfi:ObjRef", ref(wavd))
                w.put(fm, "OMFI:MOBJ:Slots", "omfi:ObjRefArray", arr([mslt(sclp(b"\0" * 12, 0, 0, hi - lo), (SR, 1), 1)]))
                md = obj("WAVE")
                w.put(md, "OMFI:MDAT:MobID", "omfi:UID", fuid)
                w.put(md, "OMFI:WAVE:AudioData", "omfi:DataValue", pcm)
                media_objs.append(md)
                muid = _uid(7000 + counter[0] + version * 1000)
                mm = obj("MMOB")
                w.put(mm, "OMFI:MOBJ:MobID", "omfi:UID", muid)
                w.put(mm, "OMFI:MOBJ:Name", "omfi:String", s(cname))
                w.put(mm, "OMFI:MOBJ:Slots", "omfi:ObjRefArray", arr([mslt(sclp(fuid, 1, 0, hi - lo), (SR, 1), 1)]))
                mobs += [fm, mm]
                clip = sclp(muid, 1, int(round(sin * SR)) - lo, clen)
            else:
                clip = sclp(masters[src], 1, int(round(sin * SR)), clen)
            if nest and gain is None:
                eff = cpnt("EFFE", "Sound", clen)
                edef = obj("EDEF")
                w.put(edef, "OMFI:EDEF:EffectID", "omfi:UniqueName", s("omfi:effect:MonoAudioGain"))
                w.put(eff, "OMFI:EFFE:EffectKind", "omfi:ObjRef", ref(edef))
                sref = cpnt("SREF", "Sound", clen)
                w.put(sref, "OMFI:SREF:RelativeScope", "omfi:UInt32", I32(0))
                w.put(sref, "OMFI:SREF:RelativeSlot", "omfi:UInt32", I32(1))
                a1 = obj("ESLT")
                w.put(a1, "OMFI:ESLT:ArgID", "omfi:ArgIDType", I32(-1))
                w.put(a1, "OMFI:ESLT:ArgValue", "omfi:ObjRef", ref(sref))
                lv = obj("CVAL")
                w.put(lv, "OMFI:CVAL:Value", "omfi:DataValue", R(0x20000000, 0x20000000))
                a2 = obj("ESLT")
                w.put(a2, "OMFI:ESLT:ArgID", "omfi:ArgIDType", I32(1))
                w.put(a2, "OMFI:ESLT:ArgValue", "omfi:ObjRef", ref(lv))
                w.put(eff, "OMFI:EFFE:EffectSlots", "omfi:ObjRefArray", arr([a1, a2]))
                ns = cpnt("NEST", "Sound", clen)
                w.put(ns, "OMFI:NEST:Slots", "omfi:ObjRefArray", arr([clip, eff]))
                comps.append(ns)
            elif gain is not None:
                e = cpnt("EFFE", "Sound", clen)
                edef = obj("EDEF")
                w.put(edef, "OMFI:EDEF:EffectID", "omfi:UniqueName", s("omfi:effect:MonoAudioGain"))
                w.put(e, "OMFI:EFFE:EffectKind", "omfi:ObjRef", ref(edef))
                a = obj("ESLT")
                w.put(a, "OMFI:ESLT:ArgID", "omfi:ArgIDType", I32(-1))
                w.put(a, "OMFI:ESLT:ArgValue", "omfi:ObjRef", ref(clip))
                lv = obj("CVAL")
                frac = Fraction(10 ** (float(gain) / 20)).limit_denominator(10000)
                w.put(lv, "OMFI:CVAL:Value", "omfi:DataValue", R(frac.numerator, frac.denominator))
                b = obj("ESLT")
                w.put(b, "OMFI:ESLT:ArgID", "omfi:ArgIDType", I32(1))
                w.put(b, "OMFI:ESLT:ArgValue", "omfi:ObjRef", ref(lv))
                w.put(e, "OMFI:EFFE:EffectSlots", "omfi:ObjRefArray", arr([a, b]))
                comps.append(e)
            else:
                comps.append(clip)
            pos = at + clen
        seq = cpnt("SEQU", "Sound", pos)
        w.put(seq, "OMFI:SEQU:Components", "omfi:ObjRefArray", arr(comps))
        slots.append(mslt(seq, (SR, 1), tid, tname))
    w.put(comp, "OMFI:MOBJ:Slots", "omfi:ObjRefArray", arr(slots))
    mobs.append(comp)

    head = obj("HEAD")
    w.put(head, "OMFI:HEAD:ByteOrder", "omfi:Int16", b"II")
    w.put(head, "OMFI:HEAD:Mobs", "omfi:ObjRefArray", arr(mobs))
    w.put(head, "OMFI:HEAD:MediaData", "omfi:ObjRefArray", arr(media_objs))
    with open(path, "wb") as fh:
        fh.write(w.build())
    return path


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "out")
    media = os.path.join(out, "media")
    make_sources(media)
    for v in (1, 2):
        make_omf(os.path.join(out, "cut_v%d.omf" % v), v, media, embed_header=(v == 1))
        make_aaf(os.path.join(out, "cut_v%d.aaf" % v), v, media, comp_rate=FPS if v == 1 else Fraction(SR))
    print("fixtures in", out)
