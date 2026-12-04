"""Which look of an object is the game's own: the one in a running world, or one that appears after
minutes of a held real-time clock? (QC cyberpunk-016/033: Kabuki's large board over the scaffolding
is plain in some takes and gets black blotches mid-take in others.)

One shot of a take (its pose from shots.json) is captured in phases, each saved whole and as a crop:
  free:   world held, real-time clock running (what hold_clock false gives)
  run<N>: the world let run N seconds (the player back where it stood), then held again, clock running
  held<N>: the real-time clock held at clock_scale for N seconds of real time, then captured

    uv run --project . python -m adapters.cyberpunk.probes.board_probe --take <take dir> [--shot t001_near_temporal_00_000]
        [--crop x0,y0,x1,y1] [--phases free,run60,free,held120]
"""
import json
import os
import sys
import time

import numpy as np
from PIL import Image

from capture import locations, paths as capture_paths

from ..adapter import CyberpunkAdapter


def arg(argv, name, default):
    return argv[argv.index(name) + 1] if name in argv else default


def main(argv):
    take = arg(argv, "--take", None)
    want = arg(argv, "--shot", "t001_near_temporal_00_000")
    crop = [int(v) for v in arg(argv, "--crop", "1300,0,1800,400").split(",")]
    phases = arg(argv, "--phases", "free,run60,free,held120").split(",")
    tk = json.load(open(os.path.join(take, "take.json")))
    shots = json.load(open(os.path.join(take, "shots.json")))
    shot = next(s for st in shots["steps"] for s in st["shots"] if s["name"] == want)
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_board", os.path.basename(take.rstrip("/")))
    os.makedirs(out, exist_ok=True)
    ad = CyberpunkAdapter({"hold_clock": False, "accumulate": 4, "lock_exposure": False})
    ad.ensure_ready(restart=False)
    ad.open()
    loc = tk["location"]
    report = {"take": take, "shot": want, "phases": []}
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        if loc.get("clock"):
            ad.set_clock(loc["clock"])
        ad.settings["render_vfov"] = max(float(s["vfov_deg"]) for st in shots["steps"] for s in st["shots"])
        ad._set_render_fov()
        ad.begin_frozen(shot)
        crops = []
        for n, ph in enumerate(phases):
            t0 = time.time()
            if ph.startswith("run"):
                ad.hide_subject(False)
                time.sleep(float(ph[3:]))
                ad.hide_subject(True)
                ad.set_camera(shot)
            elif ph.startswith("held"):
                ad.sess.cmd("rtclock", "hold %.9g" % float(ad.settings["clock_scale"]))
                time.sleep(float(ph[4:]))
            else:
                ad.sess.cmd("rtclock", "run")
                ad.set_camera(shot)
            path = os.path.join(out, "%02d_%s.bmp" % (n, ph))
            info = ad.capture(path, 240)
            img = Image.open(path).convert("RGB")
            img.save(path[:-4] + ".jpg", quality=92)
            os.remove(path)
            c = img.crop(crop)
            crops.append(c)
            a = np.asarray(c, dtype=np.float32).mean(axis=2)
            rec = {"phase": ph, "seconds": round(time.time() - t0, 1), "sim_time": info.get("sim_time"),
                   "crop_mean": round(float(a.mean()), 2), "crop_dark_share": round(float((a < 90).mean()), 4)}
            print(json.dumps(rec), flush=True)
            report["phases"].append(rec)
        ad.sess.cmd("rtclock", "run")
        sheet = Image.new("RGB", (sum(c.width for c in crops), crops[0].height))
        x = 0
        for c in crops:
            sheet.paste(c, (x, 0))
            x += c.width
        sheet.save(os.path.join(out, "crops.jpg"), quality=92)
    finally:
        ad.close()
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(report, f, indent=1)
    print("report:", os.path.join(out, "report.json"))


if __name__ == "__main__":
    main(sys.argv[1:])
