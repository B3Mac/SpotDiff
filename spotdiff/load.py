"""Open an OMF or AAF by sniffing its bytes, not its extension."""
from __future__ import annotations

import os
from typing import Dict, List, Optional

from .media import AudioSource, open_audio_file
from .model import Media, Timeline

CFB_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
OMF_MAGIC = bytes.fromhex("a4434da5486472d7")


class LoadError(Exception):
    pass


class Loaded:
    """A parsed timeline plus whatever must stay open to read its audio."""

    def __init__(self, timeline: Timeline, sources: Dict[str, AudioSource], closer=None):
        self.timeline = timeline
        self.sources = sources
        self._closer = closer
        self._files: Dict[str, AudioSource] = {}

    def source_for(self, media: Optional[Media]) -> Optional[AudioSource]:
        if media is None:
            return None
        if media.kind == "embedded":
            return self.sources.get(media.key)
        if media.kind == "file" and media.path:
            if media.path not in self._files:
                try:
                    self._files[media.path] = open_audio_file(media.path)
                except Exception:
                    self._files[media.path] = None  # type: ignore
            return self._files[media.path]
        return None

    def close(self):
        for s in list(self.sources.values()) + [s for s in self._files.values() if s]:
            try:
                s.close()
            except Exception:
                pass
        if self._closer:
            try:
                self._closer()
            except Exception:
                pass


def sniff(path: str) -> str:
    with open(path, "rb") as fh:
        head = fh.read(8)
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - 24))
        tail = fh.read(8)
    if tail == OMF_MAGIC:
        return "OMF"
    if head == CFB_MAGIC:
        return "AAF"
    if head.startswith(b"<?xml") or head.startswith(b"<AAF"):
        raise LoadError("AAF-XML isn't supported; export a binary AAF")
    raise LoadError("%s is not an OMF or AAF file" % os.path.basename(path))


def load(path: str, media_dirs: Optional[List[str]] = None) -> Loaded:
    if not os.path.isfile(path):
        raise LoadError("file not found: %s" % path)
    kind = sniff(path)
    if kind == "OMF":
        from .omf import OMFError, _Reader as OmfReader
        try:
            r = OmfReader(path, media_dirs)
            tl = r.read()
        except OMFError as e:
            raise LoadError(str(e))
        return Loaded(tl, dict(r.sources), r.f.close)
    from .aaf import AAFError, _Reader as AafReader
    try:
        r = AafReader(path, media_dirs)
        tl = r.read()
    except AAFError as e:
        raise LoadError(str(e))
    return Loaded(tl, dict(r.sources), r.close)
