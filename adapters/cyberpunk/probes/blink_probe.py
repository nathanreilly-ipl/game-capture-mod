"""Does a region of a fixed camera change from step to step in a way the world's motion cannot (people or far
buildings not drawn for a clip frame)? Steps through a take's start the way the take loop does, shoots the
given shots after every step, and measures one region of the first shot against the step before
(QC round 12, cyberpunk-081/082: a group of four people 33-38 m out not drawn at Kabuki's clip frames 27-28;
cyberpunk-071: Badlands' gas station a black block for one clip frame).

    uv run --project . python -m adapters.cyberpunk.probes.blink_probe <take dir> --shots NAME[,NAME...]
        --box x,y,w,h  [--steps 40] [--set key=value ...] [--option Category/Key=value ...] [--label L]
        [--each "lua"]  (run after every step, before the shots)

Writes out/probes/cyberpunk_blink/<location>/<label>/: the region of the first shot at every step (strip.jpg)
and report.json (per step: mean absolute difference of the region to the step before, blocks of 16 px
over 20 levels, the region's brightness).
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
from . import repl


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--shots", required=True)
    ap.add_argument("--box", required=True)
    ap.add_argument("--steps", type=int, default=40)
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--option", action="append", default=[])
    ap.add_argument("--each", default="")
    ap.add_argument("--label", default="base")
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    by = {s["name"]: s for st in shots["steps"] for s in st["shots"]}
    want = [by[n] for n in a.shots.split(",")]
    over = {"step_settle": 0, "settle_far": 120, "neutral_frames": 0, "accumulate": 1}
    for kv in a.set:
        k, v = kv.split("=", 1)
        try:
            over[k] = json.loads(v)
        except ValueError:
            over[k] = v
    if a.option:
        eo = {}
        for kv in a.option:
            k, v = kv.split("=", 1)
            eo[k] = json.loads(v)
        over["engine_options"] = eo
    bx = [float(v) for v in a.box.split(",")]
    loc = tk["location"]
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_blink", loc["id"], a.label)
    os.makedirs(out, exist_ok=True)
    ad = CyberpunkAdapter(over)
    ad.ensure_ready(restart=False)
    ad.open()
    rep = {"take": a.take, "shots": a.shots, "box": bx, "settings": over, "steps": []}
    crops, prev = [], None
    t0 = time.time()
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        ad.begin_frozen(want[0])
        for i in range(a.steps + 1):
            if i:
                st = ad.advance(1.0 / float(shots.get("fps") or 30))
            else:
                st = {}
            if a.each:
                repl.run(a.each, ad.sess)
            first = None
            for j, s in enumerate(want):
                ad.set_camera(s)
                p = os.path.join(out, "s%03d_%d.bmp" % (i, j))
                ad.capture(p, None)
                img = Image.open(p).convert("RGB")
                os.remove(p)
                if j == 0:
                    first = img
            W, H = first.size
            c = first.crop((int(bx[0] * W), int(bx[1] * H), int((bx[0] + bx[2]) * W), int((bx[1] + bx[3]) * H)))
            arr = np.asarray(c, dtype=np.float32)
            row = {"step": i, "sim_time": st.get("sim_time"), "brightness": round(float(arr.mean()), 3)}
            if prev is not None:
                d = np.abs(arr - prev).mean(axis=2)
                h, w = d.shape
                blocks = d[: h // 16 * 16, : w // 16 * 16].reshape(h // 16, 16, w // 16, 16).mean(axis=(1, 3))
                row["diff"] = round(float(d.mean()), 3)
                row["blocks20"] = int((blocks > 20).sum())
            prev = arr
            crops.append(c)
            rep["steps"].append(row)
            print(json.dumps(row), round(time.time() - t0), flush=True)
    finally:
        ad.close()
    w, h = crops[0].size
    cols = 10
    rows = (len(crops) + cols - 1) // cols
    sheet = Image.new("RGB", (w * cols, h * rows))
    for k, c in enumerate(crops):
        sheet.paste(c, ((k % cols) * w, (k // cols) * h))
    sheet.save(os.path.join(out, "strip.jpg"), quality=88)
    flagged = [r for r in rep["steps"] if r.get("blocks20", 0) >= 3]
    rep["flagged"] = [(r["step"], r["blocks20"]) for r in flagged]
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(rep, f, indent=1)
    print("flagged", rep["flagged"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
