"""No-game test of capture QC (capture/qc_captures.py) and its part of the QC site: small fake takes
under a capture root, the CPU tools run on them for real, a stand-in reviewer
(tests/qc_fake_capture_agent.py), all in a temporary CAPTURE_OUT.

    uv run --project . python tests/test_qc_captures.py
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TMP = tempfile.mkdtemp(prefix="qc_captures_test_")
os.environ["CAPTURE_OUT"] = os.path.join(TMP, "out")
sys.path.insert(0, REPO)

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from capture import config, qc, qc_captures, qc_site  # noqa: E402
from capture.util import read_json  # noqa: E402

FAKE = '"%s" "%s"' % (sys.executable, os.path.join(HERE, "qc_fake_capture_agent.py"))
ROOTS = os.path.join(TMP, "takes")
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok)))
    print("%s  %s %s" % ("ok  " if ok else "FAIL", name, detail))


def fake_take(loc, stamp, finished=True, done=None):
    """Two cameras filmed over 5 clip frames and a sweep of 6 poses, 96x54 frames."""
    d = os.path.join(ROOTS, loc, "multirig-test", stamp)
    os.makedirs(os.path.join(d, "raw"), exist_ok=True)
    os.makedirs(os.path.join(d, "package", "SYN_Cam_00"), exist_ok=True)
    os.makedirs(os.path.join(d, "multirig_qc"), exist_ok=True)
    os.makedirs(os.path.join(d, "sheets"), exist_ok=True)
    open(os.path.join(d, "package", "SYN_Cam_00", "rgb.mp4"), "wb").close()
    open(os.path.join(d, "multirig_qc", "preview_mosaic_stdm.mp4"), "wb").close()
    Image.new("RGB", (40, 20), (90, 90, 90)).save(os.path.join(d, "sheets", "time.png"))
    rows, n = [], 0
    rng = np.random.default_rng(len(loc))
    shots = []
    for fr in range(1, 6):
        cams = ["near_temporal_00", "near_temporal_01"] + (["near_sweep_t000"] * 6 if fr == 1 else [])
        for i, cam in enumerate(cams):
            n += 1
            name = "t%03d_%s_%03d" % (fr, cam, i if "sweep" in cam else 0)
            f = "raw/s%05d.bmp" % n
            a = (rng.random((54, 96, 3)) * 40 + 80 + fr).astype(np.uint8)
            Image.fromarray(a).save(os.path.join(d, f))
            rows.append({"id": "s%05d" % n, "name": name, "frame": fr, "file": f, "accepted": True, "problems": [],
                         "world_time_s": (fr - 1) / 30.0, "wall_time": "00:00:%02d.000" % fr, "width": 96, "height": 54,
                         "picture": {"saturation": 10.0, "luminance": 90.0}})
            shots.append({"name": name, "fwd": [0, 1, 0], "up": [0, 0, 1], "right": [1, 0, 0], "vfov_deg": 50.0})
    with open(os.path.join(d, "capture_log.jsonl"), "w") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in rows))
    with open(os.path.join(d, "shots.json"), "w") as fh:
        json.dump({"steps": [{"shots": shots}]}, fh)
    t = {"schema": "capture_take/v1", "job_id": loc + "-job", "game": loc.split("-")[0],
         "location": {"id": loc, "title": loc.replace("-", " ").title()}, "rig": "multirig", "settings": {},
         "started": "2026-12-04T01:00:00+00:00", "status": "captured" if finished else "running", "commit": "abc1234",
         "n_shots": n, "seconds": 12.0, "clock": "12:00", "render": {"weather": "SUNNY"}}
    if finished:
        t["finished"] = "2026-12-04T01:%02d:00+00:00" % (len(loc) % 60)
    if finished if done is None else done:      # the pool's worker marks a take done at its very last step
        t["status"], t["done"] = "done", "2026-12-04T01:%02d:30+00:00" % (len(loc) % 60)
    with open(os.path.join(d, "take.json"), "w") as fh:
        json.dump(t, fh)
    return d


def run_reviews(s, timeout=300):
    r = qc_captures.Reviews(s, log=lambda m: None)
    t0 = time.time()
    while time.time() - t0 < timeout:
        r.tick(2)
        if not r.count() and not qc_captures.waiting():
            return True
        time.sleep(0.5)
    return False


try:
    config.set_section("qc", agent_cmd=FAKE, capture_roots=[ROOTS], capture_sync_s=0)
    good = fake_take("rdr2-street-corner-001", "20261204_010000_aaaa")
    fake_take("rdr2-bad-alley-001", "20261204_010500_bbbb")
    fake_take("rdr2-half-done-001", "20261204_011000_cccc", finished=True, done=False)   # its last shot taken,
    # packaged in part (package/ there): not done yet, so not found (2026-12-05: three RDR2 captures were)
    s = qc_captures.settings()
    new = qc_captures.sync(s, log=lambda m: None)
    check("sync finds the finished takes only", sorted(new) == ["rdr2-bad-alley-001__20261204_010500_bbbb",
                                                                "rdr2-street-corner-001__20261204_010000_aaaa"], new)
    check("sync again finds nothing new", qc_captures.sync(s, log=lambda m: None) == [])
    check("both queued, oldest first", [c for _, c in qc_captures.waiting()] == new, qc_captures.waiting())
    cid, bad = "rdr2-street-corner-001__20261204_010000_aaaa", "rdr2-bad-alley-001__20261204_010500_bbbb"
    e = qc_captures.get("rdr2", cid)
    check("the entry knows its take, previews, videos and sheets",
          e["take_dir"] == os.path.realpath(good) and e["media"]["previews"] == ["multirig_qc/preview_mosaic_stdm.mp4"]
          and e["media"]["videos"] == ["package/SYN_Cam_00/rgb.mp4"] and e["media"]["sheets"] == ["sheets/time.png"])

    check("reviews run to the end", run_reviews(s))
    e = qc_captures.get("rdr2", cid)
    r = e["review"]
    check("reviewed, spots ranked", r["state"] == "reviewed" and [sp["rank"] for sp in r["spots"]] == [1, 2]
          and r["spots"][0]["what"] == "a man vanishes mid-street" and r["suggest"] == "look", r.get("note"))
    sm = read_json(os.path.join(qc_captures.prep_dir("rdr2", cid), "summary.json"))
    check("prepared: temporal_flicker over both cameras, the sweep measured on its own poses",
          sm["temporal"]["cameras"] == 2 and len(sm["sweeps"]) == 1 and sm["sweeps"][0].get("frames") == 6,
          json.dumps({"temporal": sm["temporal"]["cameras"], "sweeps": sm["sweeps"]})[:300])
    seen = open(os.path.join(qc_captures.review_dir("rdr2", cid), "seen_prompt.txt"), encoding="utf-8").read()
    check("the prompt reached the reviewer filled in, with the round reviewer's category definitions",
          "{{" not in seen and "**NPC accuracy.**" in seen and good in seen and '"cameras": 2' in seen)
    check("a reviewer that writes nothing: the review failed", qc_captures.get("rdr2", bad)["review"]["state"] == "failed",
          qc_captures.get("rdr2", bad)["review"].get("note"))
    evs = [read_json(p) for p in qc.pending_events()]
    check("events for the master session", sorted(x["kind"] for x in evs) == ["capture_review_failed", "capture_reviewed"]
          and all(x["review"] == "capture" for x in evs), [x["kind"] for x in evs])

    g = qc_captures.gaps({"spots": [{"rank": 1, "confidence": 3, "what": "x"}, {"rank": 2, "confidence": 1, "what": "y"},
                                    {"rank": 3, "confidence": 2, "what": "z", "looked_at": ["a.jpg"]}],
                          "coverage": {"frames_opened": ["a.jpg"] * 3}})
    check("a review that judged a likely spot on no picture, and opened too few, is not finished",
          len(g) == 2 and "spot 1" in g[0] and "3 pictures" in g[1], g)
    check("enough pictures and every likely spot looked at: finished",
          qc_captures.gaps({"spots": [{"rank": 1, "confidence": 3, "looked_at": ["a.jpg"]}],
                            "coverage": {"frames_opened": ["f%d.jpg" % i for i in range(12)]}}) == [])

    # Nathan's decisions and the pool's side
    try:
        qc_captures.decide("rdr2", cid, "retake")
        check("a retake needs a reason", False)
    except SystemExit:
        check("a retake needs a reason", True)
    qc_captures.decide("rdr2", cid, "drop", "the rig stands in a wall")
    d = qc_captures.decisions()
    check("a drop waits for the pool", len(d) == 1 and d[0]["action"] == "drop" and d[0]["location"] == "rdr2-street-corner-001"
          and d[0]["job_id"] == "rdr2-street-corner-001-job", d)
    qc_captures.handled("rdr2", cid, note="demoted")
    check("handled: nothing left for the pool", qc_captures.decisions() == [] and len(qc_captures.decisions(pending=False)) == 1)
    try:
        qc_captures.decide("rdr2", cid, "accept")
        check("a handled drop cannot be turned into an accept", False)
    except SystemExit:
        check("a handled drop cannot be turned into an accept", True)
    qc_captures.decide("rdr2", bad, "accept")
    check("an accept needs nothing from the pool", qc_captures.decisions() == [] and
          qc_captures.get("rdr2", bad)["decision"]["handled"]["note"] == "nothing to do")
    check("counts", qc_captures.counts("rdr2") == {"accept": 1, "retake": 0, "drop": 1, "undecided": 0}, qc_captures.counts("rdr2"))

    # promotion into the findings ledger
    f1 = qc_captures.promote("rdr2", cid, spot=1)
    led = qc.load_ledger("rdr2")["findings"]
    check("a spot promoted: an open finding with the game's next id", f1 == "rdr2-001" and qc._status(led[f1]) == "open"
          and led[f1]["source"] == "capture" and led[f1]["capture"] == cid and led[f1]["what"] == "a man vanishes mid-street", led.get(f1))
    try:
        qc_captures.promote("rdr2", cid, spot=1)
        check("a spot is promoted once", False)
    except SystemExit:
        check("a spot is promoted once", True)
    f2 = qc_captures.promote("rdr2", cid, what="the sky flickers", categories=["lighting_continuity"], confidence=3,
                             cameras=["near_temporal_01"], clip_frames=[4])
    known = [k["id"] for k in qc.known_findings("rdr2", 1)]
    check("Nathan's own finding too, and the next round's reviewer is asked about both", f2 == "rdr2-002" and known == [f1, f2], known)
    check("the capture lists what was promoted from it", [p["id"] for p in qc_captures.get("rdr2", cid)["promoted"]] == [f1, f2])

    # an interrupted review is queued again when the daemon starts
    qc_captures._set_review("rdr2", bad, state="running")
    qc_captures.Reviews(s, log=lambda m: None)
    check("an interrupted review is queued again", qc_captures.get("rdr2", bad)["review"]["state"] == "queued")
    qc_captures.enqueue("rdr2", cid, redo=True)
    check("a review done again keeps the earlier one aside", os.path.isdir(qc_captures.review_dir("rdr2", cid) + ".try1")
          and qc_captures.get("rdr2", cid)["review"]["state"] == "queued")
    bad_dir = qc_captures.get("rdr2", bad)["take_dir"]
    os.makedirs(os.path.join(bad_dir, "package", "SYN_Cam_01"), exist_ok=True)
    open(os.path.join(bad_dir, "package", "SYN_Cam_01", "rgb.mp4"), "wb").close()     # packaged since it was found
    had_prep = os.path.isdir(qc_captures.prep_dir("rdr2", bad))
    qc_captures.enqueue("rdr2", bad, redo=True, fresh=True)
    eb = qc_captures.get("rdr2", bad)
    check("a fresh redo reads the take's media again and sets its prep aside",
          "package/SYN_Cam_01/rgb.mp4" in eb["media"]["videos"] and had_prep
          and os.path.isdir(qc_captures.prep_dir("rdr2", bad) + ".try1")
          and not os.path.isdir(qc_captures.prep_dir("rdr2", bad)), eb["media"])

    # the site
    idx = [g for g in qc_site.index()["games"] if g["game"] == "rdr2"]
    check("the site lists the game and its captures", idx and len(idx[0]["captures"]) == 2, idx and idx[0]["captures"])
    v = qc_site.capture_view("rdr2", cid)
    check("the capture's page data", v and v["previews"][0]["url"].endswith("/take/multirig_qc/preview_mosaic_stdm.mp4")
          and dict(v["cameras"])["near_sweep_t000"] == 6 and v["clip_frames"] == 5 and v["summary"]["temporal"]["cameras"] == 2)
    fr = qc_site.capture_frames("rdr2", cid, "near_temporal_00")
    check("a camera's frames in clip-frame order", [f["frame"] for f in fr] == [1, 2, 3, 4, 5] and fr[0]["url"].startswith("/capframe/rdr2/"))
    res = qc_site.capture_action({"game": "rdr2", "capture": bad, "do": "decide", "action": "retake", "reason": "a cart crossed camera 3"})
    check("a decision from the page", res["decision"]["action"] == "retake" and qc_captures.decisions()[0]["capture"] == bad)
    try:
        qc_site.capture_action({"game": "rdr2", "capture": bad, "do": "decide", "action": "drop"})
        check("a bad action from the page is refused", False)
    except ValueError:
        check("a bad action from the page is refused", True)
    lt = qc_captures.list_text("rdr2")
    check("list", cid[:40] in lt and "retake*" in lt, lt)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

failed = [n for n, ok in checks if not ok]
print("%d checks, %d failed%s" % (len(checks), len(failed), ": " + ", ".join(failed) if failed else ""))
sys.exit(1 if failed else 0)
