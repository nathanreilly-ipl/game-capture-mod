"""One camera of a take through time steps: a region of its picture measured at every step (QC round 9,
cyberpunk-057: Kabuki's large board over the scaffolding gets hard-edged black blotches at some clip frames).

The take's location, the shot's pose, the world held as a take holds it (begin_frozen, with the adapter settings
given), then --steps steps of 1/fps with a shot after each; per step the region's mean and the share of its
pixels darker than --dark, and a strip of the crops.

    uv run --project . python -m adapters.cyberpunk.probes.step_crop_probe --take <take dir>
        [--shot t001_near_temporal_00_000] [--crop 0.565,0.0,0.64,0.18] [--steps 30] [--settle 120]
        [--set key=value ...] [--label NAME] [--no-go] [--wait-s S (real seconds held before each step)]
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
    ap.add_argument("--shot", default="t001_near_temporal_00_000")
    ap.add_argument("--crop", default="0.565,0.0,0.64,0.18")
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--settle", type=int, default=120)
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--dark", type=float, default=40.0)
    ap.add_argument("--wait-s", type=float, default=0.0)
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--label", default="run")
    ap.add_argument("--no-go", action="store_true")
    a = ap.parse_args(argv)
    sets = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        sets[k] = json.loads(v)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    shot = next(s for st in shots["steps"] for s in st["shots"] if s["name"] == a.shot)
    x0, y0, x1, y1 = (float(v) for v in a.crop.split(","))
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_step_crop", "%s_%s" % (time.strftime("%Y%m%d_%H%M%S"), a.label))
    os.makedirs(out, exist_ok=True)
    ad = CyberpunkAdapter(dict({"accumulate": 1}, **sets))
    ad.ensure_ready(restart=False)
    ad.open()
    rows, crops = [], []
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
        for n in range(a.steps + 1):
            if n:
                if a.wait_s:
                    time.sleep(a.wait_s)
                r = ad.advance(1.0 / a.fps)
            ad.set_camera(shot)
            path = os.path.join(out, "f%02d.bmp" % n)
            info = ad.capture(path, a.settle)
            img = Image.open(path).convert("RGB")
            W, H = img.size
            c = img.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))
            if n in (0, a.steps):
                img.save(path[:-4] + ".jpg", quality=90)
            os.remove(path)
            crops.append(c)
            g = np.asarray(c.convert("L"), dtype=np.float32)
            rec = {"step": n, "mean": round(float(g.mean()), 2), "dark": round(float((g < a.dark).mean()), 4),
                   "sim_time": info.get("sim_time"), "t": time.strftime("%H:%M:%S"),
                   "advanced_s": (r["advanced_s"] if n else None)}
            print(json.dumps(rec), flush=True)
            rows.append(rec)
    finally:
        try:
            ad.hide_subject(False)
        except Exception as e:
            print("hide_subject(False):", e)
        ad.close()
    cw = crops[0].width
    cols = 8
    sheet = Image.new("RGB", (cw * cols, crops[0].height * ((len(crops) + cols - 1) // cols)))
    for i, c in enumerate(crops):
        sheet.paste(c, ((i % cols) * cw, (i // cols) * c.height))
    sheet.save(os.path.join(out, "crops.jpg"), quality=90)
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump({"args": vars(a), "rows": rows}, f, indent=1)
    print("out:", out)


if __name__ == "__main__":
    main(sys.argv[1:])
