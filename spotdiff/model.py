"""The one shape both readers produce: a timeline of audio events."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import List, Optional

from .timecode import Rate, DEFAULT_RATE


@dataclass
class Media:
    """Where an event's audio lives.

    kind 'file'     -> `path` is an audio file on disk (linked media)
    kind 'embedded' -> the bytes sit inside the OMF/AAF at `path`; `key` finds them
    kind 'missing'  -> linked file we could not find (name kept for searching)
    """
    kind: str
    name: str
    path: str = ""
    key: str = ""
    channels: int = 1
    sample_rate: int = 48000
    length: Optional[Fraction] = None  # seconds, when known


@dataclass
class Event:
    track: str
    track_index: int
    name: str
    rec_in: Fraction            # absolute timeline seconds (start timecode included)
    rec_out: Fraction
    src_uid: str                # identity of the deepest source we could trace
    src_name: str               # its name, for matching across exports that renumber mobs
    src_in: Fraction            # seconds inside that deepest source
    media: Optional[Media] = None
    media_in: Fraction = Fraction(0)  # seconds inside the media file
    channel: int = 1                  # 1-based channel inside the media file
    gain_db: Optional[float] = None
    src_tc: Optional[Fraction] = None  # absolute source timecode seconds, if the source carries timecode
    src_tc_rate: Optional[Rate] = None

    @property
    def length(self) -> Fraction:
        return self.rec_out - self.rec_in

    @property
    def src_out(self) -> Fraction:
        return self.src_in + self.length

    @property
    def sync(self) -> Fraction:
        """Where source zero lands on the timeline. Equal sync = same edit position."""
        return self.rec_in - self.src_in

    @property
    def match_name(self) -> str:
        return normalize_name(self.src_name or self.name)

    @property
    def match_names(self) -> set:
        """Every name this clip's audio goes by (source, file, clip), normalised."""
        names = {normalize_name(self.src_name), normalize_name(self.name)}
        if self.media:
            names.add(normalize_name(self.media.name))
        names.discard("")
        return names


@dataclass
class Timeline:
    path: str
    fmt: str                      # 'OMF' or 'AAF'
    name: str
    rate: Rate = DEFAULT_RATE
    start: Fraction = Fraction(0)  # timeline start, seconds (from its timecode track)
    sample_rate: int = 48000
    tracks: List[str] = field(default_factory=list)
    events: List[Event] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    has_timecode: bool = False

    @property
    def file_name(self) -> str:
        return os.path.basename(self.path)

    @property
    def end(self) -> Fraction:
        return max((e.rec_out for e in self.events), default=self.start)

    def summary(self) -> dict:
        embedded = sum(1 for e in self.events if e.media and e.media.kind == "embedded")
        missing = sum(1 for e in self.events if not e.media or e.media.kind == "missing")
        return {
            "path": self.path,
            "file": self.file_name,
            "format": self.fmt,
            "name": self.name,
            "rate": self.rate.label,
            "start": self.start,
            "sample_rate": self.sample_rate,
            "tracks": len(self.tracks),
            "clips": len(self.events),
            "embedded": embedded,
            "missing_media": missing,
            "has_timecode": self.has_timecode,
            "warnings": list(self.warnings),
        }


_SUFFIXES = [
    re.compile(r"\.(wav|wave|bwf|aif|aiff|aifc|mxf|mp3|m4a|caf|sd2)$", re.I),
    re.compile(r"[._-](new|dup)[._-]?\d*$", re.I),        # Pro Tools .new.01 / .dup1
    re.compile(r"[._-](a\d+|l|r|c|lfe|ls|rs|ch\d+)$", re.I),  # channel suffixes
    re.compile(r"[._-]\d{1,3}$"),                          # consolidate counters _1, -01
    re.compile(r"[._-](ext|rend|render|cons|phys|aud|audio)$", re.I),
]


def normalize_name(name: str) -> str:
    n = (name or "").strip()
    for _ in range(4):
        before = n
        for rx in _SUFFIXES:
            n = rx.sub("", n)
        if n == before:
            break
    return n.lower()
