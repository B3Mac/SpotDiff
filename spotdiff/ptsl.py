"""A small Pro Tools Scripting Library (PTSL) client.

PTSL is gRPC on localhost:31416 with one method, SendGrpcRequest. Its Request
and Response messages are tiny (a header plus a JSON string), so they are
encoded by hand here instead of shipping Avid's generated protobuf code. The
only runtime dependency is grpcio. Command bodies are JSON with the proto's
snake_case field names and enum names as strings, as in Avid's SDK examples.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

ADDRESS = os.environ.get("SPOTDIFF_PTSL_ADDRESS", "localhost:31416")
METHOD = "/ptsl.PTSL/SendGrpcRequest"

# CommandId values from PTSL.proto (2025.10 SDK)
CMD = {
    "Import": 2, "GetTrackList": 3, "GetTaskStatus": 12, "HostReadyCheck": 13,
    "GetSessionSampleRate": 35, "GetSessionTimeCodeRate": 38, "GetSessionName": 42,
    "GetSessionPath": 43, "GetSessionStartTime": 44, "GetPTSLVersion": 55,
    "GetMemoryLocations": 69, "RegisterConnection": 70, "CreateMemoryLocation": 71,
    "CreateNewTracks": 72, "GetTimeAsType": 118, "ImportAudioToClipList": 123,
    "SpotClipsByID": 124, "GetClipList": 125, "CreateAudioClips": 127,
}
STATUS = {0: "Queued", 1: "Pending", 2: "InProgress", 3: "Completed", 4: "Failed",
          5: "WaitingForUserInput", 6: "CompletedWithBadResponse", 7: "FailedWithBadErrorResponse"}


class PTSLError(Exception):
    pass


# ------------------------------------------------------------- protobuf wire

def _varint(n: int) -> bytes:
    n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _field_varint(num: int, value: int) -> bytes:
    return _varint(num << 3) + _varint(value) if value else b""


def _field_bytes(num: int, value: bytes) -> bytes:
    return _varint((num << 3) | 2) + _varint(len(value)) + value if value else b""


def encode_request(command: int, body_json: str, session_id: str = "", version: Tuple[int, int, int] = (2025, 6, 0)) -> bytes:
    header = (_field_varint(2, command) + _field_varint(3, version[0]) + _field_bytes(4, session_id.encode())
              + _field_varint(5, version[1]) + _field_varint(6, version[2]))
    return _field_bytes(1, header) + _field_bytes(2, body_json.encode("utf-8"))


def _parse(buf: bytes) -> Dict[int, Any]:
    out: Dict[int, Any] = {}
    i = 0
    while i < len(buf):
        key = 0
        shift = 0
        while True:
            b = buf[i]
            i += 1
            key |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        num, wt = key >> 3, key & 7
        if wt == 0:
            v = 0
            shift = 0
            while True:
                b = buf[i]
                i += 1
                v |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
            out[num] = v
        elif wt == 2:
            ln = 0
            shift = 0
            while True:
                b = buf[i]
                i += 1
                ln |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
            out[num] = buf[i:i + ln]
            i += ln
        elif wt == 5:
            out[num] = buf[i:i + 4]
            i += 4
        elif wt == 1:
            out[num] = buf[i:i + 8]
            i += 8
        else:
            raise PTSLError("unexpected protobuf wire type %d" % wt)
    return out


def decode_response(buf: bytes) -> dict:
    top = _parse(buf)
    header = _parse(top.get(1, b""))
    return {
        "task_id": header.get(1, b"").decode() if isinstance(header.get(1), bytes) else "",
        "command": header.get(2, 0),
        "status": header.get(3, 0),
        "body": top.get(2, b"").decode("utf-8", "replace") if isinstance(top.get(2), bytes) else "",
        "error": top.get(3, b"").decode("utf-8", "replace") if isinstance(top.get(3), bytes) else "",
    }


def _identity(x: bytes) -> bytes:
    return x


# ------------------------------------------------------------- client

class Client:
    def __init__(self, address: str = "", company: str = "MixedbyBrendan", app: str = "SpotDiff",
                 timeout: float = 30.0):
        try:
            import grpc  # type: ignore
        except ImportError:
            raise PTSLError("grpcio isn't installed; run the installer again")
        self._grpc = grpc
        self.timeout = timeout
        self.channel = grpc.insecure_channel(address or os.environ.get("SPOTDIFF_PTSL_ADDRESS", ADDRESS))
        self._call = self.channel.unary_unary(METHOD, request_serializer=_identity, response_deserializer=_identity)
        self.session_id = ""
        self.version = (2025, 6, 0)
        try:
            body = self._send("RegisterConnection", {"company_name": company, "application_name": app})
        except PTSLError:
            self.version = (5, 0, 0)  # older Pro Tools only understands the old numbering
            body = self._send("RegisterConnection", {"company_name": company, "application_name": app})
        self.session_id = (body or {}).get("session_id", "")
        try:
            v = self._send("GetPTSLVersion", {}) or {}
            self.server_version = (int(v.get("version", 0)), int(v.get("version_minor", 0)),
                                   int(v.get("version_revision", 0)))
        except PTSLError:
            self.server_version = (0, 0, 0)

    def close(self):
        try:
            self.channel.close()
        except Exception:
            pass

    @property
    def has_clip_commands(self) -> bool:
        """ImportAudioToClipList / CreateAudioClips / SpotClipsByID arrived in 2025.06."""
        return self.server_version >= (2025, 6, 0)

    def _send(self, name: str, body: Optional[dict]) -> Optional[dict]:
        cmd = CMD[name]
        payload = encode_request(cmd, json.dumps(body) if body is not None else "", self.session_id, self.version)
        try:
            raw = self._call(payload, timeout=self.timeout)
        except self._grpc.RpcError as e:  # type: ignore[attr-defined]
            code = e.code() if hasattr(e, "code") else None
            if code == self._grpc.StatusCode.UNAVAILABLE:
                raise PTSLError("Pro Tools isn't answering. Open Pro Tools (2025.6 or later) with a session.")
            raise PTSLError("%s failed: %s" % (name, e.details() if hasattr(e, "details") else e))
        r = decode_response(raw)
        deadline = time.time() + 300
        while STATUS.get(r["status"]) in ("Queued", "Pending", "InProgress") and r["task_id"]:
            if time.time() > deadline:
                raise PTSLError("%s timed out in Pro Tools" % name)
            time.sleep(0.25)
            st = decode_response(self._call(encode_request(CMD["GetTaskStatus"], json.dumps({"task_id": r["task_id"]}),
                                                           self.session_id, self.version), timeout=self.timeout))
            body_status = st["status"]
            try:
                inner = json.loads(st["body"]) if st["body"] else {}
                body_status = _status_value(inner.get("status"), body_status)
            except ValueError:
                pass
            if STATUS.get(body_status) not in ("Queued", "Pending", "InProgress"):
                r = dict(r, status=body_status, body=r["body"] or "", error=st["error"])
        status = STATUS.get(r["status"], str(r["status"]))
        if status in ("Failed", "FailedWithBadErrorResponse"):
            raise PTSLError("%s: %s" % (name, _error_text(r["error"])))
        if status == "WaitingForUserInput":
            raise PTSLError("%s: Pro Tools is waiting on a dialog - check the Pro Tools window" % name)
        if not r["body"]:
            return None
        try:
            return json.loads(r["body"])
        except ValueError:
            return None

    # ------------------------------------------------------- session info
    def session_name(self) -> str:
        b = self._send("GetSessionName", None) or {}
        name = b.get("session_name", "")
        if not name:
            raise PTSLError("No session is open in Pro Tools")
        return name

    def session_path(self) -> str:
        b = self._send("GetSessionPath", None) or {}
        return ((b.get("session_path") or {}).get("path")) or ""

    def sample_rate(self) -> int:
        b = self._send("GetSessionSampleRate", None) or {}
        m = re.search(r"(\d{4,6})", str(b.get("sample_rate", "")))
        return int(m.group(1)) if m else 48000

    def timecode_rate(self) -> Tuple[int, bool, bool]:
        """(nominal fps, ntsc pull, drop)"""
        b = self._send("GetSessionTimeCodeRate", None) or {}
        v = str(b.get("current_setting", ""))
        m = re.search(r"Fps(\d+)(Drop)?", v)
        if not m:
            return 24, True, False
        digits, drop = m.group(1), bool(m.group(2))
        table = {"23976": (24, True), "24": (24, False), "25": (25, False), "2997": (30, True), "30": (30, False),
                 "47952": (48, True), "48": (48, False), "50": (50, False), "5994": (60, True), "60": (60, False)}
        fps, ntsc = table.get(digits, (24, True))
        return fps, ntsc, drop

    def start_time(self) -> str:
        b = self._send("GetSessionStartTime", None) or {}
        return b.get("session_start_time", "")

    def tc_to_samples(self, tc: str) -> Optional[int]:
        try:
            b = self._send("GetTimeAsType", {"location": {"location": tc, "time_type": "TLType_TimeCode"},
                                              "time_type": "TLType_Samples"}) or {}
            return int(str((b.get("converted_location") or {}).get("location", "")).split(".")[0])
        except (PTSLError, ValueError):
            return None

    def memory_locations(self) -> List[dict]:
        try:
            b = self._send("GetMemoryLocations", {"pagination_request": {"limit": 0, "offset": 0}}) or {}
        except PTSLError:
            return []
        return [m for m in b.get("memory_locations", []) or [] if isinstance(m, dict)]

    def memory_location_numbers(self) -> List[int]:
        return [int(m.get("number", 0)) for m in self.memory_locations()]

    # ------------------------------------------------------- editing
    def import_to_clip_list(self, paths: List[str], copy: bool = False, dest: str = "") -> Dict[str, str]:
        """Import files; returns {input path: file_id}."""
        body: Dict[str, Any] = {"file_list": paths,
                                "audio_operations": "AOperations_CopyAudio" if copy else "AOperations_AddAudio"}
        if dest:
            body["destination_path"] = dest
        b = self._send("ImportAudioToClipList", body) or {}
        out = {}
        for entry in b.get("file_list", []) or []:
            files = entry.get("destination_file_list") or []
            if files:
                out[entry.get("original_input_path", "")] = files[0].get("file_id", "")
        fails = b.get("failure_list") or []
        if fails and not out:
            raise PTSLError("Pro Tools couldn't import: %s" % ", ".join(map(str, fails[:3])))
        return out

    def create_clips(self, specs: List[dict]) -> List[str]:
        """specs: {name, file_id, start, end} in file samples. Returns one clip id per spec."""
        req = {"clip_list": [{
            "name": s["name"],
            "channel_format": "SFormat_Mono",
            "clip_info": [{
                "file_id": s["file_id"],
                "src_start_point": {"position": int(s["start"]), "time_type": "BTType_Samples"},
                "src_end_point": {"position": int(s["end"]), "time_type": "BTType_Samples"},
            }],
        } for s in specs]}
        b = self._send("CreateAudioClips", req) or {}
        ids = []
        for entry in b.get("clip_list", []) or []:
            got = entry.get("clip_ids") or []
            ids.append(got[0] if got else "")
        return ids

    def new_track(self, name: str) -> str:
        b = self._send("CreateNewTracks", {
            "number_of_tracks": 1, "track_name": name, "track_format": "TF_Mono", "track_type": "TT_Audio",
            "track_timebase": "TTB_Samples", "insertion_point_position": "TIPoint_Last"}) or {}
        names = b.get("created_track_names") or []
        return names[0] if names else name

    def spot(self, clip_id: str, track: str, samples: int) -> None:
        self._send("SpotClipsByID", {
            "src_clips": [clip_id], "dst_track_name": track,
            "dst_location_data": {"location_type": "SLType_Start",
                                  "location": {"location": str(int(samples)), "time_type": "TLType_Samples"}}})

    def marker(self, number: int, name: str, samples: int, comments: str = "", color: int = 0) -> None:
        body = {
            "number": number, "name": name[:31], "start_time": str(int(samples)), "end_time": str(int(samples)),
            "time_properties": "TP_Marker", "reference": "MLR_Absolute",
            "general_properties": {"zoom_settings": False, "pre_post_roll_times": False, "track_visibility": False,
                                   "track_heights": False, "group_enables": False, "window_configuration": False},
            "comments": comments[:255], "location": "MLC_MainRuler"}
        if color:
            body["color_index"] = color
        self._send("CreateMemoryLocation", body)


def _status_value(v, default):
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        for k, name in STATUS.items():
            if v.endswith(name):
                return k
    return default


def _error_text(err_json: str) -> str:
    try:
        d = json.loads(err_json)
        msgs = [e.get("command_error_message") or e.get("command_error_type") for e in d.get("errors", [])]
        msgs = [m for m in msgs if m]
        if msgs:
            return "; ".join(msgs)
    except (ValueError, AttributeError):
        pass
    return err_json or "unknown error"
