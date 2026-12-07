"""How much magenta smoke is in a take's pictures (QC round 16, cyberpunk-084/092: Badlands' smoker exhales a saturated
magenta cloud, the game's cigarette_smoke_exhaust effect). Per camera and clip frame (or sweep pose): the share of
pixels that are clearly magenta (red and blue both at least 30 levels over green, and within 60 of each other) and
the share among the pixels within a box around the smoker if --box is given. Reads a take's capture_log.jsonl and raw
frames (a take, a replay, or a QC round's take folder).

    uv run --project . python -m adapters.cyberpunk.probes.magenta_probe <take> [<take> ...] [--box x,y,w,h]
"""
import argparse
import json
import os
import sys
from collections import defaultdict

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "tools"))
from take_frames import frame_file  # noqa: E402


def magenta_share(path, box=None):
    im = np.asarray(Image.open(path).convert("RGB").reduce(4), np.int16)
    if box:
        h, w = im.shape[:2]
        x, y, bw, bh = box
        im = im[int(y * h):int((y + bh) * h), int(x * w):int((x + bw) * w)]
    r, g, b = im[..., 0], im[..., 1], im[..., 2]
    m = (r - g >= 30) & (b - g >= 30) & (np.abs(r - b) <= 60)
    return float(m.mean())


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("takes", nargs="+")
    ap.add_argument("--box", help="x,y,w,h as fractions of the frame")
    a = ap.parse_args(argv)
    box = [float(v) for v in a.box.split(",")] if a.box else None
    rep = {}
    for take in a.takes:
        per = defaultdict(list)
        for line in open(os.path.join(take, "capture_log.jsonl")):
            e = json.loads(line)
            if not e.get("accepted") or not e.get("file"):
                continue
            cam = e["name"].split("_", 1)[1].rsplit("_", 1)[0]
            f = frame_file(take, e["file"])
            if f:
                per[cam].append(magenta_share(f, box))
        out = {}
        for cam, v in sorted(per.items()):
            v = np.array(v)
            out[cam] = {"n": len(v), "mean_pct": round(100 * float(v.mean()), 3), "max_pct": round(100 * float(v.max()), 3),
                        "frames_over_0.5pct": int((v > 0.005).sum())}
        rep[os.path.basename(os.path.normpath(take))] = out
    print(json.dumps(rep, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
