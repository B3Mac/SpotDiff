"""Reading PCM out of WAV / AIFF / embedded essence and writing BWF files.

Only uncompressed PCM is handled here (16/24/32-bit int, 32-bit float), which
is what OMF and AAF mix-prep exports carry. Everything streams in blocks, so a
2 GB embedded file never has to fit in memory.
"""
from __future__ import annotations

import os
import struct
from fractions import Fraction
from typing import Callable, List, Optional, Tuple

BLOCK_FRAMES = 1 << 16


class AudioError(Exception):
    pass


class AudioSource:
    """Something we can read interleaved PCM frames from."""
    channels = 1
    width = 3            # bytes per sample
    sample_rate = 48000
    big_endian = False
    is_float = False
    frames = 0

    def read(self, start: int, count: int) -> bytes:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:
        pass

    @property
    def frame_bytes(self) -> int:
        return self.channels * self.width


class FragmentSource(AudioSource):
    """PCM bytes sitting in one or more byte ranges of a file (a plain WAV/AIFF
    data chunk, or an OMF's embedded media split across Bento fragments)."""

    def __init__(self, path: str, fragments: List[Tuple[int, int]], channels: int, width: int,
                 sample_rate: int, big_endian: bool, is_float: bool = False):
        self.path = path
        self.fragments = fragments
        self.channels = max(1, channels)
        self.width = width
        self.sample_rate = sample_rate
        self.big_endian = big_endian
        self.is_float = is_float
        total = sum(n for _, n in fragments)
        self.frames = total // self.frame_bytes if self.frame_bytes else 0
        self._fh = None

    def _file(self):
        if self._fh is None:
            self._fh = open(self.path, "rb")
        return self._fh

    def read(self, start: int, count: int) -> bytes:
        start = max(0, start)
        count = max(0, min(count, self.frames - start))
        want_at = start * self.frame_bytes
        want = count * self.frame_bytes
        out = bytearray()
        pos = 0
        fh = self._file()
        for off, n in self.fragments:
            if want <= 0:
                break
            if want_at < pos + n:
                skip = max(0, want_at - pos)
                take = min(n - skip, want)
                fh.seek(off + skip)
                out += fh.read(take)
                want_at += take
                want -= take
            pos += n
        return bytes(out)

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None


class StreamSource(AudioSource):
    """PCM coming from a seekable stream (AAF embedded essence)."""

    def __init__(self, opener: Callable, channels: int, width: int, sample_rate: int,
                 frames: int, big_endian: bool = False, is_float: bool = False, data_offset: int = 0):
        self.opener = opener
        self.channels = max(1, channels)
        self.width = width
        self.sample_rate = sample_rate
        self.frames = frames
        self.big_endian = big_endian
        self.is_float = is_float
        self.data_offset = data_offset
        self._stream = None

    def read(self, start: int, count: int) -> bytes:
        if self._stream is None:
            self._stream = self.opener()
        start = max(0, start)
        count = max(0, min(count, self.frames - start))
        self._stream.seek(self.data_offset + start * self.frame_bytes)
        return self._stream.read(count * self.frame_bytes)

    def close(self) -> None:
        self._stream = None


# ---------------------------------------------------------------- headers

def _ext80(b: bytes) -> float:
    """IEEE 754 80-bit extended (AIFF sample rate)."""
    exp, mant = struct.unpack(">HQ", b[:10])
    sign = -1 if exp & 0x8000 else 1
    exp &= 0x7FFF
    if exp == 0 and mant == 0:
        return 0.0
    return sign * mant * 2.0 ** (exp - 16383 - 63)


def parse_header(head: bytes, total_size: Optional[int] = None) -> dict:
    """Read a WAV/RF64/AIFF/AIFC header. Returns format info and where the
    sample data starts (`data_at`) and how long it is (`data_len`)."""
    if len(head) < 12:
        raise AudioError("audio header is too short")
    tag = head[:4]
    if tag in (b"RIFF", b"RF64", b"BW64"):
        info = {"big_endian": False, "is_float": False}
        pos = 12
        ds64_data = None
        while pos + 8 <= len(head):
            cid, size = struct.unpack("<4sI", head[pos:pos + 8])
            body = pos + 8
            if cid == b"ds64":
                ds64_data = struct.unpack("<Q", head[body + 8:body + 16])[0]
            elif cid == b"fmt ":
                fmt_tag, ch, rate, _, _, bits = struct.unpack("<HHIIHH", head[body:body + 16])
                if fmt_tag == 0xFFFE and size >= 40:
                    fmt_tag = struct.unpack("<H", head[body + 24:body + 26])[0]
                if fmt_tag not in (1, 3):
                    raise AudioError("compressed WAV (format %d) is not supported" % fmt_tag)
                info.update(channels=ch, sample_rate=rate, width=(bits + 7) // 8, is_float=fmt_tag == 3)
            elif cid == b"data":
                if size == 0xFFFFFFFF and ds64_data is not None:
                    size = ds64_data
                if total_size is not None:
                    size = min(size, max(0, total_size - body))
                info.update(data_at=body, data_len=size)
                break
            pos = body + size + (size & 1)
        if "channels" not in info or "data_at" not in info:
            raise AudioError("WAV header is incomplete")
        return info
    if tag == b"FORM" and head[8:12] in (b"AIFF", b"AIFC"):
        info = {"big_endian": True, "is_float": False}
        pos = 12
        while pos + 8 <= len(head):
            cid, size = struct.unpack(">4sI", head[pos:pos + 8])
            body = pos + 8
            if cid == b"COMM":
                ch, _, bits = struct.unpack(">hIh", head[body:body + 8])
                rate = _ext80(head[body + 8:body + 18])
                info.update(channels=ch, width=(bits + 7) // 8, sample_rate=int(round(rate)))
                if head[8:12] == b"AIFC" and size >= 22:
                    comp = head[body + 18:body + 22]
                    if comp == b"sowt":
                        info["big_endian"] = False
                    elif comp in (b"fl32", b"FL32"):
                        info["is_float"] = True
                    elif comp not in (b"NONE", b"twos", b"in24", b"in32"):
                        raise AudioError("compressed AIFF (%s) is not supported" % comp.decode("latin-1"))
            elif cid == b"SSND":
                offset = struct.unpack(">I", head[body:body + 4])[0]
                start = body + 8 + offset
                length = size - 8 - offset
                if total_size is not None:
                    length = min(length, max(0, total_size - start))
                info.update(data_at=start, data_len=length)
                break
            pos = body + size + (size & 1)
        if "channels" not in info or "data_at" not in info:
            raise AudioError("AIFF header is incomplete")
        return info
    raise AudioError("not a WAV or AIFF file")


def open_audio_file(path: str) -> FragmentSource:
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(1 << 16)
    info = parse_header(head, size)
    return FragmentSource(path, [(info["data_at"], info["data_len"])], info["channels"], info["width"],
                          info["sample_rate"], info["big_endian"], info["is_float"])


def bwf_time_reference(path: str) -> Optional[int]:
    """Sample count since midnight from a BWF bext chunk, if present."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(1 << 16)
    except OSError:
        return None
    if head[:4] not in (b"RIFF", b"RF64"):
        return None
    pos = 12
    while pos + 8 <= len(head):
        cid, size = struct.unpack("<4sI", head[pos:pos + 8])
        if cid == b"bext" and pos + 8 + 346 <= len(head):
            lo, hi = struct.unpack("<II", head[pos + 8 + 338:pos + 8 + 346])
            return lo | (hi << 32)
        if cid == b"data":
            break
        pos += 8 + size + (size & 1)
    return None


# ---------------------------------------------------------------- writing

def _to_little(data: bytes, width: int) -> bytes:
    if width == 1:
        return data
    src = memoryview(data)
    out = bytearray(len(data))
    for k in range(width):
        out[k::width] = src[width - 1 - k::width]
    return bytes(out)


def _pick_channel(data: bytes, channels: int, width: int, channel: int) -> bytes:
    if channels == 1:
        return data
    src = memoryview(data)
    frame = channels * width
    n = len(data) // frame
    out = bytearray(n * width)
    base = (channel - 1) * width
    for k in range(width):
        out[k::width] = src[base + k::frame][:n]
    return bytes(out)


def _bext(description: str, time_ref: int, originator: str = "SpotDiff") -> bytes:
    desc = description.encode("utf-8", "replace")[:256].ljust(256, b"\0")
    orig = originator.encode("ascii", "replace")[:32].ljust(32, b"\0")
    ref = b"\0" * 32
    date = b"0000-00-00"
    time = b"00:00:00"
    body = desc + orig + ref + date + time + struct.pack("<II", time_ref & 0xFFFFFFFF, time_ref >> 32)
    body += struct.pack("<H", 1) + b"\0" * 64 + b"\0" * 190
    return body


def write_wav(path: str, src: AudioSource, start: int, count: int, channel: Optional[int] = None,
              time_ref: Optional[int] = None, description: str = "") -> int:
    """Write frames [start, start+count) of `src` as a BWF WAV. `channel` (1-based)
    picks one channel; None keeps them all. Returns frames written."""
    start = max(0, start)
    count = max(0, min(count, src.frames - start))
    out_ch = 1 if channel else src.channels
    width = src.width
    data_len = count * out_ch * width
    fmt_tag = 3 if src.is_float else 1
    fmt = struct.pack("<HHIIHH", fmt_tag, out_ch, src.sample_rate, src.sample_rate * out_ch * width,
                      out_ch * width, width * 8)
    chunks = b""
    if time_ref is not None:
        bext = _bext(description, max(0, int(time_ref)))
        chunks += b"bext" + struct.pack("<I", len(bext)) + bext
    chunks += b"fmt " + struct.pack("<I", len(fmt)) + fmt
    if data_len + len(chunks) + 12 > 0xFFFFFFFF:
        raise AudioError("clip is over 4 GB, too long for a WAV")
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        fh.write(b"RIFF" + struct.pack("<I", 4 + len(chunks) + 8 + data_len + (data_len & 1)) + b"WAVE")
        fh.write(chunks)
        fh.write(b"data" + struct.pack("<I", data_len))
        done = 0
        while done < count:
            n = min(BLOCK_FRAMES, count - done)
            block = src.read(start + done, n)
            if not block:
                break
            if channel and src.channels > 1:
                block = _pick_channel(block, src.channels, width, channel)
            if src.big_endian:
                block = _to_little(block, width)
            fh.write(block)
            done += n
        if data_len & 1:
            fh.write(b"\0")
    os.replace(tmp, path)
    return count


def seconds_to_frames(t: Fraction, rate: int) -> int:
    return int(round(Fraction(t) * rate))
