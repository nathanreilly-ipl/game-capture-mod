"""Does far geometry drop out after the camera looks away? (QC round 10, cyberpunk-071: Badlands' gas station
canopy and front replaced by a black block in camera 16 at clip frame 8 alone; Kabuki camera 16's vending
machine a different model at clip frame 16 alone.)

One shot of a take, the world held as a take holds it. Per round: optionally a time step of 1/fps (taken at the
shot's view), then the camera looks away for --away-frames (up: straight up from the shot's position, as the
adapter's neutral_frames do; back: the opposite heading; none), comes back, and is captured after each of
--at frames (cumulative). Each capture's crop is compared with a reference taken first (after --ref-frames at
the pose): mean absolute difference and the share of pixels off by more than 24 levels.

    uv run --project . python -m adapters.cyberpunk.probes.neutral_probe --take <take dir>
        --shot t001_near_temporal_16_000 --crop 0.15,0.15,0.37,0.27 [--rounds 20] [--away up|back|none]
        [--away-frames 30] [--at 1,30,120,420] [--step] [--set key=value ...] [--label NAME] [--no-go]

Writes out/probes/cyberpunk_neutral/<stamp>_<label>/: report.json, crops.jpg (one row per round, a column per
--at), the reference.
"""
import argparse
import json
import os
import sys
import time

import numpy as np
from PIL import Image

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--take", required=True)
    ap.add_argument("--shot", default="t001_near_temporal_16_000")
    ap.add_argument("--crop", default="0.15,0.15,0.37,0.27")
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--away", default="up", choices=["up", "back", "none"])
    ap.add_argument("--away-frames", type=int, default=30)
    ap.add_argument("--at", default="1,30,120,420")
    ap.add_argument("--ref-frames", type=int, default=1200)
    ap.add_argument("--step", action="store_true")
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--label", default="run")
    ap.add_argument("--no-go", action="store_true")
    a = ap.parse_args(argv)
    sets = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        sets[k] = json.loads(v)
    at = [int(v) for v in a.at.split(",")]
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    shot = next(s for st in shots["steps"] for s in st["shots"] if s["name"] == a.shot)
    x0, y0, x1, y1 = (float(v) for v in a.crop.split(","))
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_neutral", "%s_%s" % (time.strftime("%Y%m%d_%H%M%S"), a.label))
    os.makedirs(out, exist_ok=True)
    ad = CyberpunkAdapter(dict({"accumulate": 1}, **sets))
    ad.ensure_ready(restart=False)
    ad.open()
    rows, grid = [], []

    def grab(n, name):
        r = ad.sess.cmd("shoot", n, name, timeout=180)
        p = ad._file(r["file"])
        img = Image.open(p).convert("RGB")
        os.remove(p)
        W, H = img.size
        return img, img.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))

    try:
        loc = tk["location"]
        if not a.no_go:
            ad.go_to(loc["position"], loc["facing_deg"])
            if loc.get("clock"):
                ad.set_clock(loc["clock"])
        ad.settings["render_vfov"] = max(float(s["vfov_deg"]) for st in shots["steps"] for s in st["shots"])
        ad._set_render_fov()
        ad._meter_shots = [shot]
        ad.begin_frozen(shot)
        pose = (np.array(shot["pos"], float), np.array(shot["right"], float), np.array(shot["fwd"], float),
                np.array(shot["up"], float), float(shot["vfov_deg"]))
        ad._pose(*pose)
        full, ref = grab(a.ref_frames, "ref")
        full.save(os.path.join(out, "reference.jpg"), quality=90)
        rg = np.asarray(ref, dtype=np.float32)
        for n in range(a.rounds):
            if a.step:
                ad._pose(*pose)
                ad._shot_since_pose = False
                ad.advance(1.0 / a.fps)
            if a.away == "up":
                ad._pose(pose[0], np.array([-1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0]), np.array([0.0, 1.0, 0.0]), pose[4])
            elif a.away == "back":
                ad._pose(pose[0], -pose[1], -pose[2], pose[3], pose[4])
            if a.away != "none":
                ad.sess.cmd("wait", a.away_frames, timeout=120)
            ad._pose(*pose)
            done, row = 0, {"round": n, "t": time.strftime("%H:%M:%S")}
            cells = []
            for f in at:
                _, c = grab(max(1, f - done), "r%d_%d" % (n, f))
                done = f
                g = np.asarray(c, dtype=np.float32)
                d = np.abs(g - rg).mean(axis=2)
                row["f%d" % f] = [round(float(d.mean()), 2), round(float((d > 24).mean()), 4)]
                cells.append(c)
            print(json.dumps(row), flush=True)
            rows.append(row)
            grid.append(cells)
    finally:
        try:
            ad.hide_subject(False)
        except Exception as e:
            print("hide_subject(False):", e)
        ad.close()
    cw, ch = grid[0][0].size
    sheet = Image.new("RGB", (cw * len(at), ch * len(grid)))
    for i, cells in enumerate(grid):
        for j, c in enumerate(cells):
            sheet.paste(c, (j * cw, i * ch))
    sheet.save(os.path.join(out, "crops.jpg"), quality=85)
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump({"args": vars(a), "rows": rows}, f, indent=1)
    print("out:", out)


if __name__ == "__main__":
    main(sys.argv[1:])
