"""People drawn in some steps and not others, from the pictures alone (QC round 18, cyberpunk-093): reads a
drawn_probe folder made with --no-toggle (no meshes taken off, so the probe itself cannot make anyone vanish) and,
per listed person in view, crops its box at each step (the box follows the person) and compares it with the
previous step's crop. A person walking or idling changes its crop a little from step to step; one that is drawn in
one step and not the next (or the reverse) changes it a lot in one step only. A step is flagged when its change is
over --ratio times the person's median change and over --floor levels of 255.

    uv run --project . python -m adapters.cyberpunk.probes.drawn_steps <drawn_probe folder> [--ratio 3] [--floor 6]

Prints the flagged steps and writes switches.jpg (each flagged person's crops through all steps) and
switches.json beside the folder's files.
"""
import argparse
import json
import os
import sys
from collections import defaultdict

import numpy as np
from PIL import Image, ImageDraw


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--ratio", type=float, default=3.0)
    ap.add_argument("--floor", type=float, default=6.0)
    ap.add_argument("--min-m", type=float, default=8.0)
    a = ap.parse_args(argv)
    rows = [json.loads(l) for l in open(os.path.join(a.folder, "people.jsonl"))]
    by = defaultdict(dict)
    for r in rows:
        if r.get("box") and r.get("lens_m", 0) >= a.min_m:
            by[r["id"]][r["step"]] = r
    steps = sorted({r["step"] for r in rows})
    pics = {k: np.asarray(Image.open(os.path.join(a.folder, "step_%02d_on.bmp" % k)).convert("RGB"), np.float32)
            for k in steps if os.path.exists(os.path.join(a.folder, "step_%02d_on.bmp" % k))}

    def crop(k, box):
        x0, y0, x1, y1 = box
        w, h = max(4, x1 - x0), max(8, y1 - y0)
        im = Image.fromarray(pics[k][y0:y0 + h, x0:x0 + w].astype(np.uint8)).resize((24, 48), Image.BOX)
        return np.asarray(im, np.float32)

    flagged, people = [], 0
    for pid, per in by.items():
        ks = [k for k in steps if k in per and k in pics]
        if len(ks) < 3:
            continue
        people += 1
        d = {}
        for k0, k1 in zip(ks, ks[1:]):
            d[k1] = float(np.abs(crop(k1, per[k1]["box"]) - crop(k0, per[k0]["box"])).mean())
        med = float(np.median(list(d.values())))
        for k, v in d.items():
            if v > a.floor and v > a.ratio * max(med, 1.0):
                r = per[k]
                flagged.append({"id": pid, "step": k, "change": round(v, 2), "median": round(med, 2),
                                "lens_m": r.get("lens_m"), "player_m": r.get("player_m"), "box": r["box"],
                                "full_on": r.get("full_on"), "proxy": r.get("proxy"), "crowd": r.get("crowd")})
    flagged.sort(key=lambda f: (f["step"], -f["change"]))
    for f in flagged:
        print(json.dumps(f))
    print("people in view over %d steps: %d; flagged steps: %d (people: %d)" % (len(steps), people, len(flagged),
                                                                             len({f["id"] for f in flagged})))
    ids = list(dict.fromkeys(f["id"] for f in flagged))
    if ids:
        S = Image.new("RGB", (64 * len(steps), 112 * len(ids)))
        for j, pid in enumerate(ids):
            for i, k in enumerate(steps):
                if k in by[pid] and k in pics:
                    x0, y0, x1, y1 = by[pid][k]["box"]
                    pad = int((y1 - y0) * 0.4) + 6
                    H, W = pics[k].shape[:2]
                    c = Image.fromarray(pics[k][max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - pad):min(W, x1 + pad)]
                                        .astype(np.uint8)).resize((64, 96))
                    S.paste(c, (i * 64, j * 112 + 16))
                hit = any(f["id"] == pid and f["step"] == k for f in flagged)
                ImageDraw.Draw(S).text((i * 64 + 2, j * 112 + 2), "%s s%d" % (pid[-4:], k),
                                       fill=(255, 60, 60) if hit else (255, 255, 0))
        S.save(os.path.join(a.folder, "switches.jpg"), quality=88)
    json.dump({"people": people, "steps": steps, "flagged": flagged}, open(os.path.join(a.folder, "switches.json"), "w"),
              indent=1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
