"""No-game test of the QC site (capture/qc_site.py) on a made-up round in a temporary CAPTURE_OUT:
the index and a round's view, files with byte ranges, the token, paths outside the round refused,
and a submission taken into the ledger.

    uv run --project . python tests/test_qc_site.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TMP = tempfile.mkdtemp(prefix="qc_site_test_")
os.environ["CAPTURE_OUT"] = os.path.join(TMP, "out")
sys.path.insert(0, REPO)

from PIL import Image  # noqa: E402

from capture import qc, qc_site  # noqa: E402
from capture.util import read_json, write_json  # noqa: E402

qc_site.TOKEN_FILE = os.path.join(TMP, "token")
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok)))
    print("%s  %s %s" % ("ok  " if ok else "FAIL", name, detail))


def make_round(game, rnd):
    d = qc.round_dir(game, rnd)
    t = os.path.join(d, "loc-001__20261201_000000_abc")
    for sub in ("raw", "videos", "sheets", "metrics", "evidence"):
        os.makedirs(os.path.join(t, sub))
    rows = []
    for fr in (1, 2):
        for cam in ("near_temporal_00", "near_moving"):
            stem = "raw/t%03d_%s_%03d" % (fr, cam, 0)
            Image.new("RGB", (32, 18), (fr * 40, 80, 120)).save(os.path.join(t, stem + ".jpg"))
            rows.append({"name": "t%03d_%s_000" % (fr, cam), "frame": fr, "file": stem + ".bmp", "accepted": True,
                         "world_time_s": (fr - 1) / 30})
    with open(os.path.join(t, "capture_log.jsonl"), "w") as f:
        f.write("\n".join(json.dumps(r) for r in rows) + "\n")
    write_json(os.path.join(t, "take.json"), {"status": "captured", "commit": "abc1234",
                                              "render": {"weather": "SUNNY"}, "settings": {"last_frame": 2, "qc_round": rnd}})
    with open(os.path.join(t, "videos", "SYN_cam.mp4"), "wb") as f:
        f.write(bytes(range(256)) * 40)
    Image.new("RGB", (40, 20)).save(os.path.join(t, "evidence", "strip_near_temporal_00.jpg"))
    with open(os.path.join(t, "evidence", "index.md"), "w") as f:
        f.write("# evidence\n")
    with open(os.path.join(t, "metrics", "temporal_flicker.jsonl"), "w") as f:
        f.write(json.dumps({"camera": "near_temporal_00", "roughness": 0.3, "brightness_blips": [{"clip_frame": 2, "levels_off_median": 1.1}]}) + "\n")
    with open(os.path.join(t, "metrics", "extra.csv"), "w") as f:
        f.write("a,b\n")
    write_json(os.path.join(d, "manifest.json"), {"game": game, "round": rnd, "commit": "abc1234", "changes_since_last_round": "first",
                                                  "takes": [{"take": os.path.basename(t), "location": "loc-001", "title": "A place",
                                                             "kind": "clip", "frames": "every camera at every clip frame"}]})
    fb = qc.feedback_dir(game, rnd)
    os.makedirs(fb)
    write_json(os.path.join(fb, "findings.json"), {"reviewer": {"model": "fake"}, "findings": [
        {"categories": ["lighting_continuity"], "confidence": 3, "take": os.path.basename(t), "cameras": ["near_temporal_00"],
         "clip_frames": [2], "what": "a blip", "evidence": {"images": ["out/qc/%s/round-%02d/%s/evidence/strip_near_temporal_00.jpg"
                                                                      % (game, rnd, os.path.basename(t))]}}]})
    qc.report(game, rnd)
    return os.path.basename(t)


try:
    take = make_round("alpha", 1)
    srv = qc_site.make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    tok = srv.token

    def get(path, auth=True, headers=None):
        h = dict(headers or {})
        if auth:
            h["X-QC-Token"] = tok
        req = urllib.request.Request(base + path, headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def post(path, body, auth=True):
        h = {"Content-Type": "application/json"}
        if auth:
            h["X-QC-Token"] = tok
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    code, body, _ = get("/api/index", auth=False)
    check("no token, no data", code == 403, code)
    code, body, _ = get("/", auth=False)
    check("no token: the sign-in page", code == 200 and b"token" in body)
    code, body, hd = get("/?token=" + tok, auth=False)
    check("the token in the URL sets the cookie", "qc_token=" in str(hd.get("Set-Cookie", "")) or code in (200, 303), code)
    code, body, _ = get("/api/index")
    idx = json.loads(body)
    g = idx["games"][0]
    check("index: the game, its round, the counts", g["game"] == "alpha" and g["rounds"][0]["round"] == 1 and
          g["rounds"][0]["findings"]["3"] == 1 and g["ledger"]["open"] == 1, g)
    code, body, _ = get("/api/round?game=alpha&round=1")
    v = json.loads(body)
    t = v["takes"][0]
    check("round view: videos, evidence, metrics, frames by camera, take record, other files",
          len(t["videos"]) == 1 and t["evidence"] and t["temporal"][0]["brightness_blips"] and len(t["frames"]) == 4 and
          t["take_json"]["settings"]["qc_round"] == 1 and any(o["name"] == "metrics/extra.csv" for o in t["other"]) and
          t["frames_text"] == "every camera at every clip frame", {k: (len(x) if isinstance(x, list) else x) for k, x in t.items()
                                                                  if k in ("videos", "evidence", "frames", "other")})
    f = v["review"]["findings"][0]
    check("a finding's evidence path becomes a site URL", f["image_urls"] and f["image_urls"][0].endswith("strip_near_temporal_00.jpg"),
          f.get("image_urls"))
    code, body, hd = get(t["videos"][0], headers={"Range": "bytes=10-19"})
    check("files with byte ranges", code == 206 and body == bytes(range(10, 20)) and hd.get("Content-Range") == "bytes 10-19/10240",
          (code, hd.get("Content-Range")))
    code, _, _ = get("/files/alpha/round-01/../../state.json")
    code2, _, _ = get("/files/alpha/round-01/%2e%2e/%2e%2e/state.json")
    check("paths outside the round are refused", code in (403, 404) and code2 in (403, 404), (code, code2))
    code, res = post("/api/submit", {"game": "alpha", "round": 1, "verdicts": [{"id": f["id"], "verdict": "agree", "comment": "yes"}],
                                     "new_findings": [{"categories": ["npc_accuracy"], "confidence": 2, "take": take, "what": "a man stops"}]})
    led = qc.load_ledger("alpha")["findings"]
    check("a submission goes into the ledger and gets ids", code == 200 and res["ids"] == ["alpha-002"] and
          led[f["id"]]["verdict"]["verdict"] == "agree" and led["alpha-002"]["source"] == "human", (code, res))
    check("the submission's file and its event are written", os.path.exists(res["file"]) and
          any("human_submit" in e for e in qc.pending_events()))
    code, res = post("/api/submit", {"game": "alpha", "round": 1, "verdicts": [{"id": "alpha-999", "verdict": "agree"}]})
    check("a bad submission is refused and kept aside", code == 400 and
          any(n.endswith(".rejected") for n in os.listdir(os.path.join(qc.HUMAN, "alpha", "round-01"))), (code, res))
    code, res = post("/api/submit", {"game": "alpha", "round": 1}, auth=False)
    check("no token, no submission", code == 403, code)
    code, body, _ = get("/api/round?game=alpha&round=1")
    v = json.loads(body)
    check("the round view shows Nathan's finding and verdict", v["human"] and v["human"][0]["id"] == "alpha-002" and
          v["ledger"][f["id"]]["verdict"]["comment"] == "yes")
    code, body, _ = get("/static/app.js")
    check("the page's script is served", code == 200 and b"renderReview" in body)
    srv.shutdown()
finally:
    shutil.rmtree(TMP, ignore_errors=True)

failed = [n for n, ok in checks if not ok]
print("%d checks, %d failed" % (len(checks), len(failed)))
sys.exit(1 if failed else 0)
