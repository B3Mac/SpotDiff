"""The SpotDiff window: a native macOS window (pywebview / WKWebView) showing
the built UI in spotdiff/web, talking to the engine through `Api`."""
from __future__ import annotations

import functools
import json
import logging
import os
import subprocess
import sys
import threading
import traceback
from fractions import Fraction
from typing import Optional

from .align import Aligner
from .diff import compare
from .load import LoadError, Loaded, load
from .report import summary, timeline_info, write_csv
from .spot import Placement, SpotOptions, export_wavs, marker_seconds, safe_name, session_timing, spot_to_protools

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web", "index.html")
ICON = os.path.join(HERE, "assets", "SpotDiff.png")
FILE_TYPES = ("OMF or AAF (*.omf;*.aaf;*.OMF;*.AAF)", "All files (*.*)")
LOG_DIR = os.path.expanduser("~/Library/Logs/SpotDiff")
log = logging.getLogger("spotdiff")


def _setup_log() -> str:
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        path = os.path.join(LOG_DIR, "spotdiff.log")
        h = logging.FileHandler(path, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
        return path
    except OSError:
        return ""


def _jsonable(v):
    """Make sure whatever goes back to the page survives JSON (a Fraction or
    bytes slipping through would otherwise leave the page waiting forever)."""
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in v]
    if isinstance(v, Fraction):
        return float(v)
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
        return None
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def _safe(fn):
    """Every call from the page returns JSON-safe data or {"error": ...},
    and anything unexpected is written to ~/Library/Logs/SpotDiff/spotdiff.log."""
    @functools.wraps(fn)
    def wrapper(*args, **kw):
        try:
            return _jsonable(fn(*args, **kw))
        except Exception as e:
            log.error("%s failed:\n%s", fn.__name__, traceback.format_exc())
            return {"error": "%s (details in ~/Library/Logs/SpotDiff/spotdiff.log)" % (e or type(e).__name__)}
    return wrapper


def _opts(o: Optional[dict]) -> SpotOptions:
    o = o or {}
    ids = o.get("ids")
    return SpotOptions(
        kinds=set(o.get("kinds") or ["added", "moved", "trimmed"]),
        only_ids=set(int(i) for i in ids) if ids is not None else None,
        prefix=str(o.get("prefix", "DIFF ")),
        markers=bool(o.get("markers", True)),
        handles=Fraction(str(o.get("handles", 3))),
        place=Placement(**{k: str(v) for k, v in (o.get("place") or {}).items()
                           if k in ("cut_tc", "session_tc", "marker") and v not in (None, "")}),
    )


class Api:
    """Everything the page can call (window.pywebview.api.*). Private state
    lives in underscore attributes so pywebview doesn't expose it."""

    def __init__(self):
        self._loaded = {"old": None, "new": None}
        self._diff = None
        self._window = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------ plumbing
    def _emit(self, event: str, payload) -> None:
        if self._window is not None:
            self._window.evaluate_js("window.__spotdiff && window.__spotdiff.emit(%s, %s)"
                                     % (json.dumps(event), json.dumps(payload)))

    def _dialog(self, kind, **kw):
        import webview
        res = self._window.create_file_dialog(kind, **kw)
        if not res:
            return None
        return res[0] if isinstance(res, (list, tuple)) else res

    # ------------------------------------------------------------ files
    @_safe
    def choose(self, which: str):
        import webview
        path = self._dialog(webview.FileDialog.OPEN, allow_multiple=False, file_types=FILE_TYPES)
        if not path:
            return {"cancelled": True}
        return self.open_path(which, path)

    @_safe
    def open_path(self, which: str, path: str):
        if which not in ("old", "new"):
            return {"error": "unknown slot"}
        try:
            loaded = load(path)
        except LoadError as e:
            return {"error": str(e)}
        except Exception as e:  # never let a strange file take the window down
            return {"error": "couldn't read %s: %s" % (os.path.basename(path), e)}
        tl = loaded.timeline
        log.info("loaded %s: %s (%s, %d tracks, %d clips, start %s, rate %s) warnings=%s", which, path, tl.fmt,
                 len(tl.tracks), len(tl.events), float(tl.start), tl.rate.label, tl.warnings)
        with self._lock:
            prev = self._loaded[which]
            self._loaded[which] = loaded
            self._diff = None
        if prev:
            prev.close()
        return {"which": which, "info": timeline_info(loaded.timeline)}

    @_safe
    def open_pair(self, paths):
        """Two files dropped together: the older one is the old cut."""
        paths = [p for p in paths if os.path.isfile(p)][:2]
        if len(paths) != 2:
            return {"error": "drop two files, or one at a time"}
        paths.sort(key=lambda p: os.path.getmtime(p))
        a = self.open_path("old", paths[0])
        b = self.open_path("new", paths[1])
        return {"old": a, "new": b}

    @_safe
    def clear(self, which: str):
        with self._lock:
            prev = self._loaded.get(which)
            self._loaded[which] = None
            self._diff = None
        if prev:
            prev.close()
        return {"ok": True}

    @_safe
    def swap(self):
        with self._lock:
            self._loaded["old"], self._loaded["new"] = self._loaded["new"], self._loaded["old"]
            self._diff = None
            return {k: (timeline_info(v.timeline) if v else None) for k, v in self._loaded.items()}

    # ------------------------------------------------------------ diff
    @_safe
    def compare(self, tolerance_ms=None):
        with self._lock:
            old, new = self._loaded["old"], self._loaded["new"]
            if not old or not new:
                return {"error": "load both cuts first"}
            tol = Fraction(str(tolerance_ms)) / 1000 if tolerance_ms not in (None, "") else None
            self._diff = compare(old.timeline, new.timeline, tol, Aligner(old, new))
            log.info("compared %s -> %s: %s", old.timeline.file_name, new.timeline.file_name, self._diff.counts())
            return summary(self._diff)

    # ------------------------------------------------------------ Pro Tools
    @_safe
    def status(self):
        from .ptsl import Client, PTSLError
        try:
            c = Client(timeout=3)
        except PTSLError as e:
            return {"running": False, "message": str(e)}
        except Exception as e:
            return {"running": False, "message": str(e)}
        try:
            try:
                name = c.session_name()
            except PTSLError:
                return {"running": True, "session": None, "ready": False, "message": "Open a session in Pro Tools",
                        "version": ".".join(map(str, c.server_version))}
            fps, ntsc, drop = c.timecode_rate()
            from .timecode import Rate
            info = {"running": True, "session": name, "sample_rate": c.sample_rate(),
                    "rate": Rate.from_nominal(fps, ntsc, drop).label, "version": ".".join(map(str, c.server_version)),
                    "ready": c.has_clip_commands}
            if not c.has_clip_commands:
                info["message"] = "Spotting needs Pro Tools 2025.6 or later"
            return info
        except PTSLError as e:
            return {"running": True, "ready": False, "message": str(e)}
        finally:
            c.close()

    @_safe
    @_safe
    def markers(self):
        """The open session's markers, with their timecode, for lining up."""
        from .ptsl import Client, PTSLError
        from .timecode import seconds_to_tc
        try:
            c = Client(timeout=4)
        except PTSLError as e:
            return {"error": str(e)}
        try:
            rate, start_s, start_samples, sr, _ = session_timing(c)
            out = []
            for m in c.memory_locations():
                if "Marker" not in str(m.get("time_properties", "TP_Marker")):
                    continue
                try:
                    tc = seconds_to_tc(marker_seconds(str(m.get("start_time", "")), rate, start_s, start_samples, sr), rate)
                except PTSLError:
                    continue
                out.append({"number": int(m.get("number", 0)), "name": str(m.get("name", "")), "tc": tc})
            return {"markers": sorted(out, key=lambda m: m["tc"]), "session_start": seconds_to_tc(start_s, rate)}
        finally:
            c.close()

    def spot(self, opts=None):
        from .ptsl import PTSLError
        with self._lock:
            d, new = self._diff, self._loaded["new"]
        if not d or not new:
            return {"error": "compare first"}
        try:
            rep = spot_to_protools(d, new, _opts(opts), progress=lambda m: self._emit("progress", m))
            return {"report": rep.as_dict()}
        except PTSLError as e:
            return {"error": str(e)}
        except Exception as e:
            return {"error": "spotting stopped: %s" % e}

    # ------------------------------------------------------------ export
    @_safe
    def export_csv(self):
        import webview
        with self._lock:
            d = self._diff
        if not d:
            return {"error": "compare first"}
        name = "%s changes.csv" % safe_name(os.path.splitext(d.new.file_name)[0])
        path = self._dialog(webview.FileDialog.SAVE, save_filename=name, directory=os.path.dirname(d.new.path))
        if not path:
            return {"cancelled": True}
        write_csv(d, path)
        return {"path": path}

    @_safe
    def export_wavs(self, opts=None):
        import webview
        with self._lock:
            d, new = self._diff, self._loaded["new"]
        if not d or not new:
            return {"error": "compare first"}
        base = self._dialog(webview.FileDialog.FOLDER, directory=os.path.dirname(d.new.path))
        if not base:
            return {"cancelled": True}
        folder = os.path.join(base, "SpotDiff %s" % safe_name(os.path.splitext(d.new.file_name)[0]))
        try:
            rep = export_wavs(d, new, _opts(opts), folder, progress=lambda m: self._emit("progress", m))
        except Exception as e:
            return {"error": "export stopped: %s" % e}
        return {"report": rep.as_dict(), "folder": folder}

    @_safe
    def reveal(self, path: str):
        if sys.platform == "darwin" and path and os.path.exists(path):
            subprocess.run(["open", "-R", path], check=False)
        return {"ok": True}


def _bind(window, api: Api):
    from webview.dom import DOMEventHandler

    def on_drop(e):
        files = (e.get("dataTransfer") or {}).get("files") or []
        paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if paths:
            api._emit("drop", paths)

    window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)


def main(argv=None) -> int:
    try:
        import webview
    except ImportError:
        print("pywebview isn't installed; run install.sh again", file=sys.stderr)
        return 1
    if not os.path.isfile(WEB):
        print("the UI hasn't been built (spotdiff/web missing)", file=sys.stderr)
        return 1
    if sys.platform == "darwin":
        try:  # name the menu bar "SpotDiff" rather than "Python"
            from Foundation import NSBundle  # type: ignore
            info = NSBundle.mainBundle().localizedInfoDictionary() or NSBundle.mainBundle().infoDictionary()
            if info is not None:
                info["CFBundleName"] = "SpotDiff"
        except Exception:
            pass
    log_path = _setup_log()
    log.info("SpotDiff starting (python %s)", sys.version.split()[0])
    api = Api()
    window = webview.create_window("SpotDiff", WEB, js_api=api, width=1280, height=860, min_size=(1040, 700),
                                   background_color="#141415", text_select=False)
    api._window = window
    args = list(argv if argv is not None else sys.argv[1:])
    files = [a for a in args if os.path.isfile(a)]

    def start(win):
        try:
            win.events.loaded.wait(15)
            _bind(win, api)
        except Exception:
            log.error("drag and drop setup failed:\n%s", traceback.format_exc())
        if files:
            api._emit("drop", files[:2])

    # http_server: WKWebView won't run ES modules from file:// URLs; pywebview's
    # server binds to 127.0.0.1 on a random port and only serves spotdiff/web.
    webview.start(start, window, http_server=True, private_mode=True, icon=ICON)
    return 0


if __name__ == "__main__":
    sys.exit(main())
