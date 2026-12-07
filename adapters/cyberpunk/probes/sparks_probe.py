"""How many sparks hang in a take's pictures (QC round 16, cyberpunk-040/079/100: a burst of sparks held in the air at
Kabuki's utility pole, from the pole's traffic and crossing lights switched off before the hold). Per shot: the share of
pixels (at a quarter of the size) that are bright and warm specks, over 60 levels brighter than the median of their 7x7
neighbourhood with red over blue; per camera the mean, the largest and the shots over 0.05%. Only poses present in
every take given are compared, so a QC round's subset and a replay can be read side by side.

    uv run --project . python -m adapters.cyberpunk.probes.sparks_probe <take> [<take> ...] [--around x,y,z0,z1,r]

--around counts only inside the picture box of a world box (x, y the centre, z0..z1 its height, r its half width; Kabuki's
pole: -1161.4,2006.1,12,19,3), shots that do not see it left out: the scene's own texture behind it is the same in every
take of the same rig, so the difference between takes is the sparks (and people passing).
"""
import json
import os
import sys
from collections import defaultdict

import numpy as np
from PIL import Image, ImageFilter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "tools"))
from take_frames import frame_file  # noqa: E402


def box_in(shot, around, size):
    """The picture rectangle (pixels of `size`) of the world box `around`, or None when it is not in front."""
    x, y, z0, z1, r = around
    c, f, u = (np.asarray(shot[k], float) for k in ("pos", "fwd", "up"))
    rt = np.cross(f, u)
    fy = size[1] / 2 / np.tan(np.radians(shot["vfov_deg"]) / 2)
    us, vs = [], []
    for dx in (-r, r):
        for dy in (-r, r):
            for z in (z0, z1):
                v = np.array([x + dx, y + dy, z]) - c
                d = v @ f
                if d <= 0.5:
                    return None
                us.append(size[0] / 2 + fy * (v @ rt) / d)
                vs.append(size[1] / 2 - fy * (v @ u) / d)
    l, t, rr, b = max(0, min(us)), max(0, min(vs)), min(size[0], max(us)), min(size[1], max(vs))
    if rr - l < 8 or b - t < 8:
        return None
    return int(l), int(t), int(rr), int(b)


def speck_share(path, rect=None):
    im = Image.open(path).convert("RGB")
    if rect:
        im = im.crop(rect)
    im = im.reduce(4)
    lum = im.convert("L")
    med = np.asarray(lum.filter(ImageFilter.MedianFilter(7)), np.int16)
    l = np.asarray(lum, np.int16)
    rgb = np.asarray(im, np.int16)
    m = (l - med > 60) & (rgb[..., 0] > rgb[..., 2] + 10)
    return float(m.mean())


def main(argv):
    around = None
    if "--around" in argv:
        i = argv.index("--around")
        around = [float(v) for v in argv[i + 1].split(",")]
        argv = argv[:i] + argv[i + 2:]
    takes = argv
    shots = {}
    for take in takes:
        for st in json.load(open(os.path.join(take, "shots.json")))["steps"]:
            for sh in st["shots"]:
                shots[sh["name"]] = sh
    per = []
    for take in takes:
        d = {}
        for line in open(os.path.join(take, "capture_log.jsonl")):
            e = json.loads(line)
            if e.get("accepted") and e.get("file"):
                f = frame_file(take, e["file"])
                if f:
                    d[e["name"]] = f
        per.append(d)
    common = sorted(set.intersection(*(set(d) for d in per)))
    rep = {}
    for take, d in zip(takes, per):
        by = defaultdict(list)
        for name in common:
            rect = None
            if around:
                rect = box_in(shots[name], around, Image.open(d[name]).size)
                if rect is None:
                    continue
            by[name.split("_", 1)[1].rsplit("_", 1)[0]].append((name, speck_share(d[name], rect)))
        out = {}
        for cam, v in sorted(by.items()):
            s = np.array([x[1] for x in v])
            worst = max(v, key=lambda x: x[1])
            out[cam] = {"n": len(v), "mean_pct": round(100 * float(s.mean()), 4), "max_pct": round(100 * float(s.max()), 4),
                        "worst": worst[0], "over_0.05pct": int((s > 0.0005).sum())}
        rep[os.path.basename(os.path.normpath(take))] = out
    print(json.dumps(rep, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
