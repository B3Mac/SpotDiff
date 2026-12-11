"""Compare two timelines.

Each clip is identified by the source it plays (deepest mob, or its name when
an exporter renumbers mobs) and the stretch of that source it uses. A clip in
the new cut that uses the same stretch of the same source as one in the old cut
is the same clip; how far its sync point moved is the shift, and how its source
in/out changed is the trim. Anything with no counterpart was added or removed.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from .model import Event, Timeline
from .timecode import Rate, offset_label, seconds_to_tc

KINDS = ("added", "moved", "trimmed", "level", "removed", "unchanged")


@dataclass
class Change:
    id: int
    kind: str                      # added / moved / trimmed / level / removed / unchanged
    new: Optional[Event]
    old: Optional[Event]
    shift: Fraction = Fraction(0)  # timeline movement of the material (new - old)
    head: Fraction = Fraction(0)   # source in moved by (positive = starts later / shorter head)
    tail: Fraction = Fraction(0)   # source out moved by (positive = ends later / longer tail)
    track_moved: bool = False
    gain_delta: Optional[float] = None
    also_moved: bool = False       # trimmed clips that also shifted

    @property
    def at(self) -> Fraction:
        """Where this change sits on the new timeline."""
        if self.new is not None:
            return self.new.rec_in
        return self.old.rec_in + self.shift  # type: ignore[union-attr]

    @property
    def event(self) -> Event:
        return self.new or self.old  # type: ignore[return-value]

    @property
    def spottable(self) -> bool:
        return self.new is not None and self.kind in ("added", "moved", "trimmed", "level")


@dataclass
class Group:
    """Neighbouring changes of the same kind and shift, for one marker each."""
    kind: str
    start: Fraction
    end: Fraction
    shift: Fraction
    changes: List[Change] = field(default_factory=list)


@dataclass
class DiffResult:
    old: Timeline
    new: Timeline
    tolerance: Fraction
    changes: List[Change]

    @property
    def rate(self) -> Rate:
        return self.new.rate

    def counts(self) -> Dict[str, int]:
        c = {k: 0 for k in KINDS}
        for ch in self.changes:
            c[ch.kind] += 1
        return c

    def groups(self, gap: Fraction = Fraction(1)) -> List[Group]:
        out: List[Group] = []
        for ch in sorted((c for c in self.changes if c.kind != "unchanged"), key=lambda c: (c.at, c.kind)):
            ev = ch.event
            end = ch.at + ev.length
            g = out[-1] if out else None
            same = g and g.kind == ch.kind and abs(g.shift - ch.shift) <= self.tolerance
            if same and ch.at <= g.end + gap:  # type: ignore[union-attr]
                g.end = max(g.end, end)  # type: ignore[union-attr]
                g.changes.append(ch)  # type: ignore[union-attr]
            else:
                out.append(Group(ch.kind, ch.at, end, ch.shift, [ch]))
        return out

    def describe(self, ch: Change) -> str:
        r = self.rate
        bits = []
        if ch.kind == "added":
            return "new clip"
        if ch.kind == "removed":
            return "gone from the new cut (was at %s)" % seconds_to_tc(ch.old.rec_in, r)  # type: ignore[union-attr]
        if ch.shift and abs(ch.shift) > self.tolerance:
            bits.append("moved %s" % offset_label(ch.shift, r))
        if abs(ch.head) > self.tolerance:
            word = "head trimmed" if ch.head > 0 else "head extended"
            bits.append("%s %s" % (word, offset_label(abs(ch.head), r).replace("+", "")))
        if abs(ch.tail) > self.tolerance:
            word = "tail extended" if ch.tail > 0 else "tail trimmed"
            bits.append("%s %s" % (word, offset_label(abs(ch.tail), r).replace("+", "")))
        if ch.gain_delta:
            bits.append("level %+.1f dB" % ch.gain_delta)
        if ch.track_moved:
            bits.append("track %s -> %s" % (ch.old.track, ch.new.track))  # type: ignore[union-attr]
        return ", ".join(bits) or "same"


def default_tolerance(rate: Rate) -> Fraction:
    """Half a frame: anything smaller is rounding between exporters, not an edit."""
    return Fraction(1, 2) / rate.actual


def compare(old: Timeline, new: Timeline, tolerance: Optional[Fraction] = None, aligner=None) -> DiffResult:
    """`aligner(n, o)`, when given, is the last resort for clips whose sources
    can't be lined up from the files' metadata (re-consolidated media, renumbered
    mobs): it finds n's audio inside o's and returns where n starts, in o's
    source coordinates, or None."""
    tol = tolerance if tolerance is not None else default_tolerance(new.rate)
    aligned: Dict[Tuple[int, int], Fraction] = {}

    def positions(n: Event, o: Event):
        key = (id(n), id(o))
        if key in aligned:
            return aligned[key], o.src_in
        if n.src_uid == o.src_uid or n.src_tc is None or o.src_tc is None:
            return n.src_in, o.src_in
        return n.src_tc, o.src_tc

    def overlap(n: Event, o: Event) -> Fraction:
        a, b = positions(n, o)
        return max(Fraction(0), min(a + n.length, b + o.length) - max(a, b))

    def shift_of(n: Event, o: Event) -> Fraction:
        a, b = positions(n, o)
        return (n.rec_in - a) - (o.rec_in - b)

    by_uid: Dict[str, List[Event]] = defaultdict(list)
    by_name: Dict[str, List[Event]] = defaultdict(list)
    for e in old.events:
        by_uid[e.src_uid].append(e)
        for nm in e.match_names:
            by_name[nm].append(e)

    changes: List[Change] = []
    used: Dict[int, bool] = {}
    for n in new.events:
        cands = [o for o in by_uid.get(n.src_uid, []) if overlap(n, o) > 0]
        named: List[Event] = []
        if not cands:
            seen = set()
            for nm in n.match_names:
                for o in by_name.get(nm, []):
                    if id(o) not in seen:
                        seen.add(id(o))
                        named.append(o)
            if aligner is not None:
                # same name, but different mobs and no source timecode: the offsets may
                # belong to different (re-consolidated) files, so line them up by audio.
                # Exact sample matching first; correlation only if that finds nothing.
                todo = sorted((o for o in named if not _same_coordinates(n, o)),
                              key=lambda o: (o.track != n.track, abs(o.rec_in - n.rec_in)))[:24]
                for fuzzy in (False, True):
                    for o in (todo if not fuzzy else todo[:4]):
                        try:
                            x = aligner(n, o, fuzzy=True) if fuzzy else aligner(n, o)
                        except TypeError:  # an aligner without the fuzzy option
                            x = None
                        except Exception:
                            x = None
                        if x is not None:
                            aligned[(id(n), id(o))] = x
                    if any(overlap(n, o) > 0 for o in todo):
                        break
            cands = [o for o in named if overlap(n, o) > 0]
        if not cands and aligner is not None:
            # same name but the metadata can't line them up: look for the audio itself
            # renamed clip? only nearby old clips of similar length are worth a look
            pool = named or sorted((o for o in old.events if o.media is not None and id(o) not in used
                                    and abs(o.length - n.length) <= n.length / 2
                                    and abs(o.rec_in - n.rec_in) <= 30),
                                   key=lambda o: abs(o.rec_in - n.rec_in))
            for o in pool[:8]:
                try:
                    x = aligner(n, o)
                except Exception:
                    x = None
                if x is not None:
                    aligned[(id(n), id(o))] = x
                    if overlap(n, o) > 0:
                        cands.append(o)
        if not cands:
            changes.append(Change(0, "added", n, None))
            continue

        def score(o: Event):
            sh = abs(shift_of(n, o))
            return (sh > tol, _track_distance(n.track, o.track), id(o) in used, -overlap(n, o), sh,
                    abs(o.rec_in - n.rec_in))
        o = min(cands, key=score)
        shift = shift_of(n, o)
        if abs(shift) <= tol:
            shift = Fraction(0)
        a, b = positions(n, o)
        head = a - b
        tail = (a + n.length) - (b + o.length)
        trimmed = abs(head) > tol or abs(tail) > tol
        gain_delta = None
        if abs((n.gain_db or 0) - (o.gain_db or 0)) >= 0.5:
            gain_delta = round((n.gain_db or 0) - (o.gain_db or 0), 1)
        if trimmed:
            kind = "trimmed"
        elif shift or o.track != n.track:  # same time on another track still moved
            kind = "moved"
        elif gain_delta is not None:
            kind = "level"
        else:
            kind = "unchanged"
        changes.append(Change(0, kind, n, o, shift, head if abs(head) > tol else Fraction(0),
                              tail if abs(tail) > tol else Fraction(0), o.track != n.track, gain_delta,
                              bool(shift) and trimmed))
        used[id(o)] = True
        # a clip in the new cut can cover several old ones that were joined
        for other in cands:
            if other is not o and abs(shift_of(n, other) - shift) <= tol:
                used[id(other)] = True

    for o in old.events:
        if id(o) not in used:
            changes.append(Change(0, "removed", None, o, _neighbour_shift(o, changes)))

    changes.sort(key=lambda c: (c.at, c.event.track_index, KINDS.index(c.kind)))
    for i, c in enumerate(changes, 1):
        c.id = i
    return DiffResult(old, new, tol, changes)


def _track_distance(a: str, b: str) -> int:
    """0 same track, 1 same channel side (Audio 7_R vs Audio 5_R), 2 otherwise."""
    if a == b:
        return 0
    sa, sb = a.rsplit("_", 1)[-1].lower(), b.rsplit("_", 1)[-1].lower()
    if sa in ("l", "r", "c", "lfe", "ls", "rs") and sa == sb:
        return 1
    return 2


def _same_coordinates(n: Event, o: Event) -> bool:
    """Can n.src_in and o.src_in be compared directly?"""
    if n.src_uid == o.src_uid or (n.src_tc is not None and o.src_tc is not None):
        return True
    if n.media and o.media and n.media.kind == "file" and o.media.kind == "file":
        return n.media.path == o.media.path
    return False


def _neighbour_shift(o: Event, changes: List[Change]) -> Fraction:
    """Where a removed clip would sit in the new cut: take the shift of whatever
    surviving material covered the same moment, else the nearest survivor."""
    best = None
    for c in changes:
        if c.old is None or c.new is None:
            continue
        if c.old.rec_in <= o.rec_in < c.old.rec_out:
            mapped = o.rec_in + c.shift
            if c.new.rec_in <= mapped <= c.new.rec_out:
                return c.shift
        d = (c.old.track != o.track, abs(c.old.rec_in - o.rec_in))
        if best is None or d < best[0]:
            best = (d, c.shift)
    return best[1] if best else Fraction(0)
