"""spotdiff OLD NEW [--csv out.csv] [--wavs DIR] [--spot] ..."""
from __future__ import annotations

import argparse
import os
import sys
from fractions import Fraction

from . import __version__
from .align import Aligner
from .diff import compare
from .load import LoadError, load
from .report import text, write_csv
from .spot import Placement, SpotOptions, export_wavs, spot_to_protools


def dump(tl) -> str:
    """Everything SpotDiff read from one file, one clip per line (no audio)."""
    from .timecode import seconds_to_tc
    r = tl.rate
    out = ["== %s  [%s] sequence '%s'  %s  start %s  %d Hz  tracks: %s" % (
        tl.file_name, tl.fmt, tl.name, r.label, seconds_to_tc(tl.start, r), tl.sample_rate, ", ".join(tl.tracks))]
    for w in tl.warnings:
        out.append("   note: %s" % w)
    for e in tl.events:
        m = e.media
        out.append("   %-10s %-28s %s-%s  src=%-28s in=%.4fs  id=%s  media=%s:%s@%.4fs ch%d%s%s" % (
            e.track[:10], e.name[:28], seconds_to_tc(e.rec_in, r, True), seconds_to_tc(e.rec_out, r, True),
            e.src_name[:28], float(e.src_in), e.src_uid[-12:], m.kind if m else "none", (m.name if m else "")[:24],
            float(e.media_in), e.channel,
            "  srcTC=%s" % seconds_to_tc(e.src_tc, e.src_tc_rate or r) if e.src_tc is not None else "",
            "  gain=%+.1f" % e.gain_db if e.gain_db is not None else ""))
    out.append("")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="spotdiff", description="Diff two OMF/AAF cuts and spot the changes into Pro Tools.")
    ap.add_argument("old", help="the cut you've been working to (OMF or AAF)")
    ap.add_argument("new", help="the new cut (OMF or AAF)")
    ap.add_argument("--media", action="append", default=[], help="extra folder to look for linked media in")
    ap.add_argument("--tolerance-ms", type=float, help="ignore moves smaller than this (default: half a frame)")
    ap.add_argument("--all", action="store_true", help="list unchanged clips too")
    ap.add_argument("--no-audio-match", action="store_true", help="match clips by metadata only")
    ap.add_argument("--dump", action="store_true", help="print every clip each file was read as (for troubleshooting)")
    ap.add_argument("--csv", help="write the change list as CSV")
    ap.add_argument("--wavs", metavar="DIR", help="write a timestamped BWF per change into DIR")
    ap.add_argument("--spot", action="store_true", help="spot the changes into the open Pro Tools session")
    ap.add_argument("--kinds", default="added,moved,trimmed", help="which changes to spot (added,moved,trimmed,level)")
    ap.add_argument("--prefix", default="DIFF ", help="name prefix for new tracks")
    ap.add_argument("--no-markers", action="store_true")
    ap.add_argument("--handles", type=float, default=3.0, help="seconds of handle to keep (default 3)")
    ap.add_argument("--line-up", metavar="CUT_TC", help="a timecode in the new cut to line up (e.g. 01:00:00:00)")
    ap.add_argument("--to", metavar="SESSION_TC", help="...with this session timecode (e.g. 03:00:00:00)")
    ap.add_argument("--to-marker", metavar="NAME_OR_NUMBER", help="...or with this session marker")
    ap.add_argument("--version", action="version", version="spotdiff " + __version__)
    a = ap.parse_args(argv)

    try:
        old = load(a.old, a.media)
        new = load(a.new, a.media)
    except LoadError as e:
        print("spotdiff: %s" % e, file=sys.stderr)
        return 2
    if a.dump:
        for tl in (old.timeline, new.timeline):
            print(dump(tl))
    tol = Fraction(a.tolerance_ms) / 1000 if a.tolerance_ms is not None else None
    d = compare(old.timeline, new.timeline, tol, None if a.no_audio_match else Aligner(old, new))
    for tl in (old.timeline, new.timeline):
        for w in tl.warnings:
            print("note (%s): %s" % (tl.file_name, w), file=sys.stderr)
    print(text(d, a.all))
    if (a.to or a.to_marker) and not a.line_up:
        from .report import suggested_anchor
        a.line_up = suggested_anchor(new.timeline)
    opts = SpotOptions(kinds=set(k.strip() for k in a.kinds.split(",") if k.strip()), prefix=a.prefix,
                       markers=not a.no_markers, handles=Fraction(a.handles),
                       place=Placement(a.line_up or "", a.to or "", a.to_marker or ""))
    code = 0
    if a.csv:
        write_csv(d, a.csv)
        print("\nwrote %s" % a.csv)
    if a.wavs:
        from .ptsl import PTSLError
        try:
            rep = export_wavs(d, new, opts, a.wavs)
        except PTSLError as e:
            print("spotdiff: %s" % e, file=sys.stderr)
            return 3
        print("\nwrote %d WAV(s) to %s" % (rep.clips, a.wavs))
        for s in rep.skipped:
            print("  skipped %s" % s)
    if a.spot:
        from .ptsl import PTSLError
        try:
            rep = spot_to_protools(d, new, opts, progress=lambda s: print("  " + s, file=sys.stderr))
            print("\nspotted %d clip(s) on %d track(s), %d marker(s) in %s" % (
                rep.clips, len(rep.tracks), rep.markers, rep.session))
            for s in rep.skipped + rep.warnings:
                print("  note: %s" % s)
        except PTSLError as e:
            print("spotdiff: %s" % e, file=sys.stderr)
            code = 3
    old.close()
    new.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
