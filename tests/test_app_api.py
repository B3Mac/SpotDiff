"""Drive the app's Api object the way the page does, against a fake Pro Tools."""
import json, os, shutil, sys, tempfile
from fractions import Fraction
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
import fixtures
from mock_protools import FakeProTools

folder = tempfile.mkdtemp(prefix="spotdiff-api-")
fixtures.make_sources(os.path.join(folder, "media"))
fixtures.make_omf(os.path.join(folder, "v1.omf"), 1, os.path.join(folder, "media"))
fixtures.make_aaf(os.path.join(folder, "v2.aaf"), 2, os.path.join(folder, "media"))
sess = os.path.join(folder, "Mix"); os.makedirs(sess)
fake = FakeProTools(session_path=os.path.join(sess, "Mix.ptx"))
os.environ["SPOTDIFF_PTSL_ADDRESS"] = "127.0.0.1:%d" % fake.serve()
from spotdiff.app import Api

class FakeWindow:
    def __init__(self): self.js = []
    def evaluate_js(self, s): self.js.append(s)
    def create_file_dialog(self, kind, **kw): return [os.path.join(folder, "out")] if kind == 20 else [os.path.join(folder, "changes.csv")]

api = Api(); api._window = FakeWindow()
ok = True
def check(c, m):
    global ok; ok = ok and c; print(("  ok   " if c else "  FAIL ") + m)
st = api.status(); check(st["ready"] and st["session"] == "Fake Session", "status sees the session")
check("error" in api.open_path("old", os.path.join(folder, "nope.omf")), "missing file -> error")
check(api.open_path("old", os.path.join(folder, "v2.aaf"))["info"]["format"] == "AAF", "load AAF")
check(api.open_path("new", os.path.join(folder, "v1.omf"))["info"]["format"] == "OMF", "load OMF")
sw = api.swap(); check(sw["old"]["format"] == "OMF", "swap")
s = api.compare(None); json.dumps(s)
check(s["counts"]["added"] == 1 and s["changed"] == 7, "compare via api (JSON-safe)")
ids = [r["id"] for r in s["rows"] if r["spottable"] and r["kind"] in ("added", "moved", "trimmed")]
res = api.spot({"ids": ids, "prefix": "V2 ", "handles": 2, "markers": True})
check("report" in res and res["report"]["clips"] == len(ids), "spot via api: %s" % res.get("report", res))
check(any("progress" in j for j in api._window.js), "progress messages reach the page")
check(fake.tracks[0].startswith("V2 "), "track prefix used")
csv = api.export_csv(); check(os.path.isfile(csv["path"]), "csv export")
import webview  # noqa
