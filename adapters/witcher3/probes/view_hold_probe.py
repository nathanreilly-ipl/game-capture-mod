"""Whether a camera's brightness change over a clip is its view or the game's exposure (witcher3-038): the
poses of several clip frames of a take captured at ONE held instant, in an interleaved order (A B A B ...),
so that no game time passes and each pose follows a different one. If the poses' mean brightness differs
as in the take, and the repeats of one pose agree, the change over the clip is what the camera sees.

    uv run --project . python -m adapters.witcher3.probes.view_hold_probe --shots <take>/shots.json
        --names t004_near_moving_003,t012_near_moving_011 [--repeats 2] [--take <take>] [--tag name]

The place, the clock, the subject hidden, the world held at the take's first shot (as a take), then the
named shots in turn, --repeats rounds. Prints each capture's mean (0-255, the mean of R, G, B) and the take's
own frame of that shot beside it (with --take). Writes out/probes/witcher3/view_hold/<tag>/.
"""
import argparse
import json
import os
import time

import numpy as np
from PIL import Image

from capture import adapters_registry, paths as capture_paths
from capture import locations as locs


def mean_of(path):
    return float(np.asarray(Image.open(path).convert("RGB"), dtype=np.float32).mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", required=True)
    ap.add_argument("--names", required=True, help="comma-separated shot names of shots.json")
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--take", default="", help="the take folder, for its own frames of the same shots")
    ap.add_argument("--location", default="witcher3-novigrad-docks-001")
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--no-goto", action="store_true")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    a = ap.parse_args()
    shots = json.load(open(a.shots))
    by_name = {s["name"]: s for st in shots["steps"] for s in st["shots"]}
    names = a.names.split(",")
    out = os.path.join(capture_paths.OUT, "probes", "witcher3", "view_hold", a.tag)
    os.makedirs(out, exist_ok=True)
    take_files = {}
    if a.take:
        for line in open(os.path.join(a.take, "capture_log.jsonl")):
            r = json.loads(line)
            if r.get("name") in names and r.get("file"):
                take_files[r["name"]] = os.path.join(a.take, r["file"])
    ad = adapters_registry.get("witcher3")({})
    ad.ensure_ready(restart=False)
    ad.open()
    loc = locs.get(os.path.join(capture_paths.OUT, "locations", "locations.json"), a.location)
    if not a.no_goto:
        ad.enter_place(loc.get("place"))
        ad.go_to(loc["position"], loc.get("facing_deg", 0.0))
        ad.set_clock(a.clock)
    ad.prepare_take(shots)
    rows = []
    try:
        ad.hide_subject(True)
        ad.begin_frozen(shots["steps"][0]["shots"][0])
        for rep in range(a.repeats):
            for nm in names:
                ad.set_camera(by_name[nm])
                p = os.path.join(out, "%s_r%d.bmp" % (nm, rep))
                info = ad.capture(p, None)
                rows.append({"name": nm, "repeat": rep, "mean": round(mean_of(p), 3), "sim_time": info["sim_time"],
                             "problems": info["health"]["problems"]})
                print(json.dumps(rows[-1]), flush=True)
        ad.end_frozen()
    finally:
        ad.hide_subject(False)
    summary = {}
    for nm in names:
        ms = [r["mean"] for r in rows if r["name"] == nm]
        summary[nm] = {"held_means": ms, "take_mean": round(mean_of(take_files[nm]), 3) if nm in take_files else None}
    rep = {"shots": a.shots, "names": names, "instants": sorted({r["sim_time"] for r in rows}), "rows": rows,
           "summary": summary}
    json.dump(rep, open(os.path.join(out, "view_hold.json"), "w"), indent=1)
    print(json.dumps(summary, indent=1))
    print("instants", rep["instants"])


if __name__ == "__main__":
    main()
