"""A fake Pro Tools PTSL server for tests: speaks the same gRPC method and
records what SpotDiff asks it to do."""
from __future__ import annotations

import json
import os
import sys
from concurrent import futures

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import grpc  # noqa: E402

from spotdiff.ptsl import CMD, _field_bytes, _field_varint, _parse  # noqa: E402
from spotdiff.timecode import Rate, tc_to_seconds  # noqa: E402

NAMES = {v: k for k, v in CMD.items()}


class FakeProTools:
    def __init__(self, start="00:59:58:00", rate=Rate.from_nominal(24, True), sr=48000, version=(2025, 10, 0),
                 session_path="/tmp/fake/Session.ptx"):
        self.start, self.rate, self.sr, self.version = start, rate, sr, version
        self.session_path = session_path
        self.calls = []
        self.files = {}
        self.clips = {}
        self.tracks = []
        self.spots = []
        self.markers = []
        self._n = 0
        self.locations = [{"number": 1, "name": "existing", "start_time": "00:59:58:00", "time_properties": "TP_Marker"}]

    def add_marker(self, number, name, start_time):
        self.locations.append({"number": number, "name": name, "start_time": start_time, "time_properties": "TP_Marker"})

    def markers_made(self):
        return [{"number": m["number"], "name": m["name"], "start_time": m["start_time"], "time_properties": "TP_Marker"}
                for m in self.markers]

    def _id(self, p):
        self._n += 1
        return "%s-%04d" % (p, self._n)

    def handle(self, name, body, header):
        self.calls.append((name, body, header))
        if name == "RegisterConnection":
            return {"session_id": "sess-1"}
        if name == "GetPTSLVersion":
            v = self.version
            return {"version": v[0], "version_minor": v[1], "version_revision": v[2]}
        if name == "GetSessionName":
            return {"session_name": "Fake Session"}
        if name == "GetSessionPath":
            return {"session_path": {"path": self.session_path, "info": {"is_online": True}}}
        if name == "GetSessionSampleRate":
            return {"sample_rate": "SR_%d" % self.sr}
        if name == "GetSessionTimeCodeRate":
            return {"current_setting": "STCR_Fps23976"}
        if name == "GetSessionStartTime":
            return {"session_start_time": self.start}
        if name == "GetTimeAsType":
            tc = body["location"]["location"]
            return {"converted_location": {"time_type": "TLType_Samples",
                                           "location": str(int(tc_to_seconds(tc, self.rate) * self.sr))}}
        if name == "GetMemoryLocations":
            return {"memory_locations": self.locations + self.markers_made()}
        if name == "ImportAudioToClipList":
            out = []
            for p in body["file_list"]:
                assert os.path.isfile(p), p
                fid = self._id("file")
                self.files[fid] = p
                out.append({"original_input_path": p, "destination_file_list": [
                    {"file_id": fid, "file_path": p, "clip_id_list": [self._id("whole")]}]})
            return {"file_list": out, "failure_list": []}
        if name == "CreateAudioClips":
            res = []
            for c in body["clip_list"]:
                info = c["clip_info"][0]
                assert info["file_id"] in self.files
                assert info["src_start_point"]["time_type"] == "BTType_Samples"
                cid = self._id("clip")
                self.clips[cid] = (self.files[info["file_id"]], info["src_start_point"]["position"],
                                   info["src_end_point"]["position"], c["name"])
                res.append({"clip_ids": [cid]})
            return {"clip_list": res}
        if name == "CreateNewTracks":
            n = body["track_name"]
            self.tracks.append(n)
            return {"number_of_tracks": 1, "created_track_names": [n]}
        if name == "SpotClipsByID":
            assert body["dst_track_name"] in self.tracks
            loc = body["dst_location_data"]
            assert loc["location"]["time_type"] == "TLType_Samples"
            self.spots.append((body["src_clips"][0], body["dst_track_name"], int(loc["location"]["location"])))
            return None
        if name == "CreateMemoryLocation":
            self.markers.append(body)
            return None
        raise RuntimeError("unhandled " + name)

    def serve(self, port=0):
        fake = self

        def call(raw, ctx):
            top = _parse(raw)
            header = _parse(top.get(1, b""))
            cmd = header.get(2, 0)
            body = top.get(2, b"").decode()
            name = NAMES.get(cmd, str(cmd))
            try:
                resp = fake.handle(name, json.loads(body) if body else {}, header)
                status = 3
                err = b""
            except Exception as e:  # report like Pro Tools does
                resp = None
                status = 4
                err = json.dumps({"errors": [{"command_error_type": "PT_UnknownError",
                                              "command_error_message": str(e)}]}).encode()
            hdr = _field_varint(2, cmd) + _field_varint(3, status)
            out = _field_bytes(1, hdr)
            if resp is not None:
                out += _field_bytes(2, json.dumps(resp).encode())
            out += _field_bytes(3, err)
            return out

        handler = grpc.method_handlers_generic_handler("ptsl.PTSL", {
            "SendGrpcRequest": grpc.unary_unary_rpc_method_handler(call, request_deserializer=None,
                                                                   response_serializer=None)})
        self.server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
        self.server.add_generic_rpc_handlers((handler,))
        self.port = self.server.add_insecure_port("127.0.0.1:%d" % port)
        self.server.start()
        return self.port

    def stop(self):
        self.server.stop(0)
