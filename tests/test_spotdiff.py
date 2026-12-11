"""End-to-end tests: fixtures -> readers -> diff -> WAVs and a fake Pro Tools.

Run:  python3 tests/test_spotdiff.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fixtures  # noqa: E402
from spotdiff.diff import compare  # noqa: E402
from spotdiff.load import LoadError, load  # noqa: E402
from spotdiff.media import open_audio_file  # noqa: E402
from spotdiff.spot import SpotOptions, spot_to_protools  # noqa: E402
from spotdiff.timecode import Rate, frames_to_tc, offset_label, seconds_to_tc, tc_to_frames  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def kinds(d):
    import re
    return sorted((c.kind, re.sub(r"_\d+$", "", c.event.name)) for c in d.changes)


EXPECTED = sorted([("trimmed", "MX_bed"), ("trimmed", "VO_line1"), ("removed", "SFX_whoosh"),
                   ("added", "SFX_door"), ("trimmed", "MX_bed"), ("moved", "VO_line2"), ("moved", "SFX_hit")])


def test_timecode():
    print("timecode")
    df = Rate.from_nominal(30, ntsc=True, drop=True)
    for tc in ("00:00:59;29", "00:01:00;02", "00:10:00;00", "01:00:00;00", "23:59:59;29"):
        check(frames_to_tc(tc_to_frames(tc, df), df) == tc, "drop-frame round trip " + tc)
    r = Rate.from_any(Fraction(2997, 100))
    check(r.actual == Fraction(30000, 1001) and r.nominal == 30, "29.97 stored as 2997/100 normalises")
    r24 = Rate.from_nominal(24, True)
    check(seconds_to_tc(Fraction(86400) / r24.actual, r24) == "01:00:00:00", "23.976 one hour")
    check(offset_label(-Fraction(12) / r24.actual, r24) == "-12f", "offset label")


def test_diffs(folder):
    print("diffs")
    for a, b in [("cut_v1.omf", "cut_v2.omf"), ("cut_v1.aaf", "cut_v2.aaf"), ("cut_v1.omf", "cut_v2.aaf"),
                 ("cut_v1.aaf", "cut_v2.omf")]:
        old, new = load(os.path.join(folder, a)), load(os.path.join(folder, b))
        d = compare(old.timeline, new.timeline)
        check(kinds(d) == EXPECTED, "%s -> %s finds the 7 expected changes" % (a, b))
        vo2 = [c for c in d.changes if c.event.name == "VO_line2"][0]
        check(vo2.shift == Fraction(-12) / fixtures.FPS, "%s -> %s VO_line2 moved exactly -12f" % (a, b))
        check(vo2.gain_delta == 3.0, "%s -> %s level change read (+3 dB)" % (a, b))
        gone = [c for c in d.changes if c.kind == "removed"][0]
        check(seconds_to_tc(gone.at, d.rate) == "01:00:06:00", "removed clip mapped before the cut")
        old.close()
        new.close()
    old, new = load(os.path.join(folder, "cut_v1_bento1.omf")), load(os.path.join(folder, "cut_v2.aaf"))
    check(kinds(compare(old.timeline, new.timeline)) == EXPECTED, "older Bento 1.0d4 OMF layout reads and diffs")
    old.close()
    new.close()
    # re-consolidated exports: new mob IDs, new trimmed media, numbered names, no tape mobs
    from spotdiff.align import Aligner
    for a, b in [("cons_v1.omf", "cons_v2.omf"), ("cons_v1.omf", "cut_v2.aaf"), ("cut_v1.aaf", "cons_v2.omf")]:
        old, new = load(os.path.join(folder, a)), load(os.path.join(folder, b))
        plain = compare(old.timeline, new.timeline)
        d = compare(old.timeline, new.timeline, aligner=Aligner(old, new))
        check(kinds(d) == EXPECTED, "%s -> %s (re-consolidated media) matched by audio" % (a, b))
        vo2 = [c for c in d.changes if c.event.name.startswith("VO_line2")][0]
        check(vo2.shift == Fraction(-12) / fixtures.FPS, "%s -> %s moved clip still exact (-12f)" % (a, b))
        mx2 = [c for c in d.changes if c.event.name.startswith("MX_bed") and c.new and c.new.rec_in > c.new.rec_in.__class__(3607)]
        check(bool(mx2) and mx2[0].shift == Fraction(-12) / fixtures.FPS, "%s -> %s split music clip lines up (-12f)" % (a, b))
        old.close()
        new.close()
    # the shape of a real Media 100/Premiere mix-prep re-export: nested clips,
    # re-consolidated media, 16-bit vs 24-bit, 1 s vs 2 s handles, and one clip
    # whose audio was resampled differently (not bit-identical)
    old, new = load(os.path.join(folder, "mp_v1.omf")), load(os.path.join(folder, "mp_v2.omf"))
    check(len(old.timeline.events) == 5 and len(new.timeline.events) == 6, "nested clips (NEST + scope refs) are read")
    d = compare(old.timeline, new.timeline, aligner=Aligner(old, new))
    check(kinds(d) == EXPECTED, "16-bit/1 s-handle export vs 24-bit/2 s-handle export: same 7 changes")
    hit = [c for c in d.changes if c.event.name.startswith("SFX_hit")][0]
    check(hit.kind == "moved" and hit.shift == Fraction(-12) / fixtures.FPS, "resampled clip still matched exactly (-12f)")
    old.close()
    new.close()
    for a in ("cut_v1.omf", "cut_v1.aaf"):
        x, y = load(os.path.join(folder, a)), load(os.path.join(folder, a))
        d = compare(x.timeline, y.timeline)
        check(all(c.kind == "unchanged" for c in d.changes), "%s against itself: no changes" % a)


def test_bad_files(folder):
    print("bad input")
    p = os.path.join(folder, "junk.omf")
    with open(p, "wb") as fh:
        fh.write(b"\0" * 4096)
    try:
        load(p)
        check(False, "junk file rejected")
    except LoadError as e:
        check("not an OMF or AAF" in str(e), "junk file rejected with a plain message")
    # a truncated OMF
    t = os.path.join(folder, "trunc.omf")
    with open(os.path.join(folder, "cut_v1.omf"), "rb") as fh:
        data = fh.read()
    with open(t, "wb") as fh:
        fh.write(data[:len(data) // 2] + data[-24:])
    try:
        load(t)
        check(False, "truncated OMF rejected")
    except LoadError as e:
        check(True, "truncated OMF rejected: %s" % e)


def test_app_json():
    print("app plumbing")
    from spotdiff.app import _jsonable
    v = _jsonable({"a": Fraction(1, 3), "b": [b"x", float("nan")], "c": {1: Fraction(2)}})
    import json
    json.dumps(v)
    check(v == {"a": 1 / 3, "b": ["x", None], "c": {"1": 2.0}}, "anything returned to the page is JSON-safe")


def test_spot(folder):
    print("spot to fake Pro Tools")
    from mock_protools import FakeProTools
    from spotdiff.ptsl import Client
    sess = os.path.join(folder, "Fake Session")
    os.makedirs(sess, exist_ok=True)
    fake = FakeProTools(session_path=os.path.join(sess, "Fake Session.ptx"))
    port = fake.serve()
    try:
        old = load(os.path.join(folder, "cut_v1.omf"))
        new = load(os.path.join(folder, "cut_v2.aaf"))
        d = compare(old.timeline, new.timeline)
        client = Client(address="127.0.0.1:%d" % port)
        rep = spot_to_protools(d, new, SpotOptions(), client=client)
        check(rep.clips == 6, "6 clips spotted (added, moved, trimmed)")
        check(fake.tracks == ["DIFF DIA", "DIFF SFX", "DIFF MX"], "one new track per source track, in order")
        check(rep.markers == len([g for g in d.groups()]), "a marker per change group (%d)" % rep.markers)
        check(all(m["number"] >= 2 for m in fake.markers), "markers skip existing memory location numbers")
        header = fake.calls[-1][2]
        check(header.get(3) == 2025 and header.get(5) == 6, "requests carry the 2025.6 API version")
        # placement: session starts 00:59:58:00, so 01:00:07:12 is 9s 12f later at 23.976
        r = Rate.from_nominal(24, True)
        start = int(Fraction(tc_to_frames("00:59:58:00", r)) / r.actual * 48000)
        by_clip = {cid: (trk, pos) for cid, trk, pos in fake.spots}
        ok = True
        for ch in d.changes:
            if not ch.spottable:
                continue
            want = start + int(round((ch.new.rec_in - Fraction(tc_to_frames("00:59:58:00", r)) / r.actual) * 48000))
            hits = [v for k, v in by_clip.items() if fake.clips[k][3] == ch.event.name and v[1] == want]
            ok = ok and bool(hits)
        check(ok, "every clip lands on its exact sample")
        # the cut clip must hold exactly the right audio
        vo = [k for k, v in fake.clips.items() if v[3] == "VO_line1"][0]
        path, a, b, _ = fake.clips[vo]
        src = open_audio_file(path)
        got = src.read(a, b - a)
        full = fixtures.pcm_of(os.path.join(folder, "media", "VO_line1.wav"))
        at = int(Fraction(1, 2) * 48000) * 3
        check(got == full[at:at + len(got)] and (b - a) == int(Fraction(7, 2) * 48000),
              "VO_line1 clip = source 0.5s..4.0s, sample exact, with handles left in the file")
        check(path.startswith(os.path.join(sess, "Audio Files")), "media written into the session's Audio Files")
        client.close()
        old.close()
        new.close()
    finally:
        fake.stop()
    # lining up: the cut's 01:00:00:00 onto a session marker / timecode elsewhere
    from spotdiff.spot import Placement
    for how, place in [("marker in samples", Placement("01:00:00:00", "", "Spot 3")),
                       ("marker in timecode", Placement("01:00:00:00", "", "7")),
                       ("typed timecode", Placement("01:00:00:00", "03:00:00:00", ""))]:
        fake = FakeProTools(session_path=os.path.join(sess, "Fake Session.ptx"))
        r = Rate.from_nominal(24, True)
        three = int(Fraction(tc_to_frames("03:00:00:00", r)) / r.actual * 48000)
        fake.add_marker(5, "Spot 3", str(three))
        fake.add_marker(7, "Spot 3 TC", "03:00:00:00")
        port = fake.serve()
        try:
            old = load(os.path.join(folder, "cut_v1.omf"))
            new = load(os.path.join(folder, "cut_v2.aaf"))
            d = compare(old.timeline, new.timeline)
            spot_to_protools(d, new, SpotOptions(place=place), client=Client(address="127.0.0.1:%d" % port))
            vo2 = [c for c in d.changes if c.event.name == "VO_line2"][0]
            want = three + int(round((vo2.new.rec_in - Fraction(tc_to_frames("01:00:00:00", r)) / r.actual) * 48000))
            names = {cid: fake.clips[cid][3] for cid, _, _ in fake.spots}
            got = [pos for cid, _, pos in fake.spots if names[cid] == "VO_line2"]
            check(got == [want], "line up 01:00:00:00 to 03:00:00:00 via %s: VO_line2 lands exactly" % how)
            old.close()
            new.close()
        finally:
            fake.stop()
    fake = FakeProTools(session_path=os.path.join(sess, "Fake Session.ptx"))
    port = fake.serve()
    try:
        from spotdiff.ptsl import PTSLError
        old = load(os.path.join(folder, "cut_v1.omf"))
        new = load(os.path.join(folder, "cut_v2.aaf"))
        d = compare(old.timeline, new.timeline)
        try:
            spot_to_protools(d, new, SpotOptions(place=Placement("01:00:00:00", "", "Nope")),
                             client=Client(address="127.0.0.1:%d" % port))
            check(False, "unknown marker refused")
        except PTSLError as e:
            check("No marker" in str(e) and not fake.tracks, "unknown marker refused before touching the session")
        try:
            spot_to_protools(d, new, SpotOptions(place=Placement("01:00:10:00", "00:59:58:00", "")),
                             client=Client(address="127.0.0.1:%d" % port))
            check(False, "line-up before session start refused")
        except PTSLError as e:
            check("before the session start" in str(e) and not fake.tracks, "line-up before session start refused, nothing changed")
    finally:
        fake.stop()
    # old Pro Tools gets a clear message
    fake2 = FakeProTools(version=(2024, 10, 0))
    port2 = fake2.serve()
    try:
        from spotdiff.ptsl import PTSLError
        old = load(os.path.join(folder, "cut_v1.omf"))
        new = load(os.path.join(folder, "cut_v2.omf"))
        d = compare(old.timeline, new.timeline)
        try:
            spot_to_protools(d, new, SpotOptions(), client=Client(address="127.0.0.1:%d" % port2))
            check(False, "old Pro Tools refused")
        except PTSLError as e:
            check("2025.6" in str(e), "old Pro Tools refused with a version message")
    finally:
        fake2.stop()


def main():
    folder = tempfile.mkdtemp(prefix="spotdiff-test-")
    try:
        fixtures.make_sources(os.path.join(folder, "media"))
        for v in (1, 2):
            fixtures.make_omf(os.path.join(folder, "cut_v%d.omf" % v), v, os.path.join(folder, "media"),
                              embed_header=(v == 1), block_kb=1 if v == 1 else 4)
            fixtures.make_aaf(os.path.join(folder, "cut_v%d.aaf" % v), v, os.path.join(folder, "media"),
                              comp_rate=fixtures.FPS if v == 1 else Fraction(fixtures.SR))
        fixtures.make_omf(os.path.join(folder, "cut_v1_bento1.omf"), 1, os.path.join(folder, "media"), bento_v1=True)
        for v in (1, 2):
            fixtures.make_omf(os.path.join(folder, "cons_v%d.omf" % v), v, os.path.join(folder, "media"), consolidate=True)
        fixtures.make_omf(os.path.join(folder, "mp_v1.omf"), 1, os.path.join(folder, "media"), consolidate=True,
                          nest=True, bits=16, handle=1.0)
        fixtures.make_omf(os.path.join(folder, "mp_v2.omf"), 2, os.path.join(folder, "media"), consolidate=True,
                          nest=True, bits=24, handle=2.0, tweak="SFX_hit")
        test_timecode()
        test_diffs(folder)
        test_bad_files(folder)
        test_app_json()
        test_spot(folder)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    print("\n%s" % ("ALL PASSED" if not FAILS else "%d FAILED" % len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
