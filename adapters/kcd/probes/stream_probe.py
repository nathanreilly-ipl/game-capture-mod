"""How long after a fresh start does a place stream in fully? (QC round 3, kcd-011/012: Rattay's clip,
the first take after the game started, has its houses at their lowest level of detail, blocky
lowest-mip textures and simple meshes, in all 30 clip frames; rounds 1 and 2 at the same pose,
taken later in a run, were sharp.)

    uv run --project . python -m adapters.kcd.probes.stream_probe --take <a take folder> [--camera near_temporal_00]
        [--every 5] [--seconds 180] [--crop 0.0,0.0,1.0,0.45] [--fresh]

--fresh closes the game first, so the place is the first one after a start, as in the worker. At
the take's location (the adapter's go_to, as a take does), the world running, one frame of the
camera's first pose every --every seconds for --seconds: the crop's sharpness (mean absolute
Laplacian, levels of 255) and its change from the last frame. The houses stream in when the
sharpness stops rising. Frames and report.json under out/probes/kcd_stream/<time>/.
"""
import argparse
import json
import os
import time

import numpy as np
from PIL import Image

from capture import paths as capture_paths

from ..adapter import KcdAdapter
from .. import launch


def sharpness(a):
    g = a.mean(axis=2)
    lap = np.abs(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:])
    return float(lap.mean())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--take", required=True)
    ap.add_argument("--camera", default="near_temporal_00")
    ap.add_argument("--every", type=float, default=5.0)
    ap.add_argument("--seconds", type=float, default=180.0)
    ap.add_argument("--crop", default="0.0,0.0,1.0,0.45")
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args(argv)
    take = json.load(open(os.path.join(a.take, "take.json"), encoding="utf-8"))
    shots = json.load(open(os.path.join(a.take, "shots.json"), encoding="utf-8"))
    pose = next(sh for st in shots["steps"] for sh in st["shots"] if a.camera in sh["name"])
    out = os.path.join(capture_paths.OUT, "probes", "kcd_stream", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out)
    x, y, w, h = (float(v) for v in a.crop.split(","))
    if a.fresh:
        launch.close_game()
    ad = KcdAdapter()
    ad.ensure_ready(restart=True)
    ad.open()
    loc = take["location"]
    report = {"take": a.take, "camera": a.camera, "crop": a.crop, "fresh": a.fresh, "samples": []}
    t_arrive = None
    try:
        ad.settings["populate_s"] = 0
        ad.go_to(loc["position"], loc["facing_deg"])
        t_arrive = time.time()
        ad._pose(pose["pos"], pose["fwd"], pose["up"], float(pose["vfov_deg"]))
        prev = None
        while time.time() - t_arrive < a.seconds:
            t = time.time() - t_arrive
            p = os.path.join(out, "f_%04d.bmp" % int(t))
            ad._shoot(p, 2, "stream")
            im = np.asarray(Image.open(p).convert("RGB"), dtype=np.float32)
            H, W = im.shape[:2]
            c = im[int(y * H):int((y + h) * H), int(x * W):int((x + w) * W)]
            s = sharpness(c)
            d = float(np.abs(c - prev).mean()) if prev is not None else None
            prev = c
            Image.fromarray(im.astype(np.uint8)).resize((W // 2, H // 2)).save(p[:-4] + ".jpg", quality=85)
            os.remove(p)
            report["samples"].append({"t_s": round(t, 1), "sharpness": round(s, 3), "change": None if d is None else round(d, 3)})
            print("t=%6.1f s  sharpness %.3f  change %s" % (t, s, "-" if d is None else "%.3f" % d), flush=True)
            time.sleep(max(0.0, a.every - (time.time() - t_arrive - t)))
    finally:
        with open(os.path.join(out, "report.json"), "w") as f:
            json.dump(report, f, indent=1)
    print("report:", os.path.join(out, "report.json"))


if __name__ == "__main__":
    main()
