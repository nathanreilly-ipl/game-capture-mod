"""Does one camera's picture depend on where the camera before it pointed? (QC cyberpunk-014: at the
Cherry Blossom Market every camera's brightness steps at clip frames 12 and 20 in three takes, where
the moving camera's forward vector crosses due east.)

In one held instant (no time step), the take's shots are captured in turns: --prev A, then --probe, then
--prev B, then --probe again, --rounds times. The probe shot is the same pose every time; if its pictures
after A and after B differ more than its pictures after the same one, the previous pose leaves something
behind. Shots are named as in the capture log (t012_near_moving_011).

    uv run --project . python -m adapters.cyberpunk.probes.order_probe <take dir>
        --prev t011_near_moving_010,t012_near_moving_011 --probe t012_near_temporal_16_011 [--rounds 3]
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--prev", required=True)
    ap.add_argument("--probe", required=True)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--neutral", type=int, default=0, help="frames at a neutral pose (the probe's position, looking straight up) before the probe")
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    by = {s["name"]: s for st in shots["steps"] for s in st["shots"]}
    prevs = [by[n] for n in a.prev.split(",")]
    probe = by[a.probe]
    over = {k: json.loads(v) for k, v in (kv.split("=", 1) for kv in a.set)}
    ad = CyberpunkAdapter(over)
    ad.ensure_ready(restart=False)
    ad.open()
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_order")
    os.makedirs(out, exist_ok=True)
    loc = tk["location"]
    pics = {n: [] for n in a.prev.split(",")}
    prevpics = {n: [] for n in a.prev.split(",")}
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        ad.begin_frozen(shots["steps"][0]["shots"][0])
        for r in range(a.rounds):
            for p in prevs:
                for which, sh in (("prev", p), ("probe", probe)):
                    if which == "probe" and a.neutral:
                        ad.set_camera(dict(sh, fwd=[0.0, 0.0, 1.0], up=[0.0, 1.0, 0.0], right=[-1.0, 0.0, 0.0]))
                        ad.sess.cmd("wait", a.neutral, timeout=120)
                    ad.set_camera(sh)
                    path = os.path.join(out, "%d_%s_%s.bmp" % (r, p["name"], which))
                    info = ad.capture(path, None)
                    img = np.asarray(Image.open(path).convert("L").resize((640, 360), Image.BOX), dtype=np.float32)
                    os.remove(path)
                    (pics if which == "probe" else prevpics)[p["name"]].append(img)
                    print(r, p["name"], which, round(float(img.mean()), 3), info.get("sim_time"), flush=True)
    finally:
        ad.close()
    names = list(pics)
    rep = {"probe": a.probe, "prev": names}
    for n in names:
        rep["probe_mean_after_" + n] = [round(float(x.mean()), 3) for x in pics[n]]
        rep["prev_mean_" + n] = [round(float(x.mean()), 3) for x in prevpics[n]]
    same = [float(np.abs(pics[n][i] - pics[n][j]).mean()) for n in names for i in range(len(pics[n])) for j in range(i)]
    cross = [float(np.abs(x - y).mean()) for x in pics[names[0]] for y in pics[names[1]]]
    rep["probe_diff_after_same"] = round(float(np.mean(same)), 3) if same else None
    rep["probe_diff_after_different"] = round(float(np.mean(cross)), 3)
    m0, m1 = np.mean(pics[names[0]], 0), np.mean(pics[names[1]], 0)
    Image.fromarray(np.clip(np.abs(m1 - m0) * 8, 0, 255).astype(np.uint8)).save(os.path.join(out, "probe_after_diff_x8.png"))
    print(json.dumps(rep, indent=1))
    with open(os.path.join(out, "report_%s.json" % loc["id"]), "w") as f:
        json.dump(rep, f, indent=1)


if __name__ == "__main__":
    main(sys.argv[1:])
