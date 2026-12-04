"""Does where the camera stands DURING a time step change what another camera sees after it?

    uv run --project . python -m adapters.witcher3.probes.step_view_probe [--location witcher3-novigrad-docks-001]
        [--shots <take>/shots.json] [--a near_temporal_00] [--b near_temporal_16]
        [--pattern aaaabbbbaabbab] [--prime 0] [--tag name]

QC round 6, witcher3-023: at Novigrad Docks camera 00 changed along a band of water from clip frame
1 to 2 and never again. In a take the camera stands at the last shot of a clip frame while the world
steps to the next one (camera 16 there), but through the pre-roll it stood at the first shot (camera
00) instead, so only clip frame 1 of camera 00 was rendered after steps taken from its own pose.

The probe sets up a take as capture/runner.py does (place, clock, the subject hidden, the world held
at camera A, the adapter's pre-roll at A), then for each letter of `pattern` puts the camera at A or
B, lets `--prime` frames pass, steps 1/fps, and captures camera A and camera B. It prints the mean
difference of each camera's capture against the one a step before, split by whether the camera
during that step moved (a->b, b->a) or not (a->a, b->b), over the whole picture and the hottest
band (the 1/8 of rows with the most change on the moves). A change that only comes with a move is a
camera-dependent state the game updates on its tick and not on a held frame.

Saves the captures and difference maps (x4) under out/probes/witcher3/step_view/<tag>/.
"""
import argparse
import json
import os
import time

import numpy as np
from PIL import Image

from capture import adapters_registry, paths as capture_paths
from capture import locations as locs

TAKE = os.path.join(capture_paths.OUT, "qc", "witcher3", "round-06",
                    "witcher3-novigrad-docks-001__20261126_024211_6-park30", "shots.json")


def load(p):
    return np.asarray(Image.open(p).convert("RGB"), dtype=np.float32)


def shot_of(shots, cam):
    for st in shots["steps"]:
        for sh in st["shots"]:
            if cam in sh["name"]:
                return sh
    raise SystemExit("no camera %s in the shots" % cam)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", default="witcher3-novigrad-docks-001")
    ap.add_argument("--shots", default=TAKE)
    ap.add_argument("--a", default="near_temporal_00")
    ap.add_argument("--b", default="near_temporal_16")
    ap.add_argument("--pattern", default="aaaabbbbaabbabab")
    ap.add_argument("--step-b", default="shot", choices=["shot", "turned", "centre", "centre_up"],
                    help="where 'b' steps from: camera B, camera A turned round, halfway between A and B facing as A, "
                         "or halfway facing straight down")
    ap.add_argument("--prime", type=int, default=0, help="frames at the step pose before stepping")
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--no-setup", action="store_true", help="the world is held already (a probe before)")
    ap.add_argument("--set", action="append", default=[], help="adapter setting key=json")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    a = ap.parse_args()
    settings = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        settings[k] = json.loads(v)
    out = os.path.join(capture_paths.OUT, "probes", "witcher3", "step_view", a.tag)
    os.makedirs(out, exist_ok=True)
    shots = json.load(open(a.shots))
    A, B = shot_of(shots, a.a), shot_of(shots, a.b)
    ad = adapters_registry.get("witcher3")(settings)
    ad.ensure_ready(restart=False)
    ad.open()
    loc = locs.get(os.path.join(capture_paths.OUT, "locations", "locations.json"), a.location)
    if not a.no_setup:
        ad.enter_place(loc.get("place"))
        ad.go_to(loc["position"], loc.get("facing_deg", 0.0))
        ad.set_clock(a.clock)
        ad.hide_subject(True)
        ad.begin_frozen(A)
        for _ in range(int(getattr(ad, "preroll_steps", 0))):
            ad.advance(1.0 / a.fps)
    SB = B
    if a.step_b == "turned":
        SB = dict(A, fwd=[-v for v in A["fwd"][:2]] + [A["fwd"][2]], up=[-v for v in A["up"][:2]] + [A["up"][2]])
    elif a.step_b.startswith("centre"):
        mid = [(p + q) / 2 for p, q in zip(A["pos"], B["pos"])]
        SB = dict(A, pos=mid)
        if a.step_b == "centre_up":
            SB = dict(A, pos=mid, fwd=[0.0, 0.0001, -1.0], up=[0.0, 1.0, 0.0001])
    rows = []
    prev = {}
    where_prev = "a"
    for i, where in enumerate(a.pattern):
        ad.set_camera(A if where == "a" else SB)
        if a.prime:
            ad.wait_frames(a.prime)
        r = ad.advance(1.0 / a.fps)
        cur = {}
        for cam, sh in (("a", A), ("b", B)):
            ad.set_camera(sh)
            p = os.path.join(out, "%02d_%s_step%s.bmp" % (i, cam, where))
            ad.capture(p, None)
            cur[cam] = load(p)
        row = {"i": i, "step_at": where, "moved": where != where_prev, "advanced_ms": round(1000 * r["advanced_s"], 3)}
        if prev:
            for cam in ("a", "b"):
                d = np.abs(cur[cam] - prev[cam]).mean(axis=2)
                row[cam + "_diff"] = round(float(d.mean()), 3)
                row[cam + "_rows"] = d.mean(axis=1)
                Image.fromarray(np.clip(d * 4, 0, 255).astype(np.uint8)).save(os.path.join(out, "%02d_%s_diff.png" % (i, cam)))
        rows.append(row)
        prev = cur
        where_prev = where
        print(i, where, {k: v for k, v in row.items() if not k.endswith("_rows")}, flush=True)
    report = {"location": a.location, "a": a.a, "b": a.b, "pattern": a.pattern, "prime": a.prime, "step_b": a.step_b, "rows": []}
    for cam in ("a", "b"):
        moved = [r for r in rows if cam + "_diff" in r and r["moved"]]
        still = [r for r in rows if cam + "_diff" in r and not r["moved"]]
        if not moved or not still:
            continue
        prof = np.mean([r[cam + "_rows"] for r in moved], axis=0) - np.mean([r[cam + "_rows"] for r in still], axis=0)
        k = max(1, len(prof) // 8)
        band = np.argsort(prof)[-k:]
        sm = [float(r[cam + "_rows"][band].mean()) for r in moved]
        ss = [float(r[cam + "_rows"][band].mean()) for r in still]
        res = {"camera": cam, "whole_moved": round(float(np.mean([r[cam + "_diff"] for r in moved])), 3),
               "whole_still": round(float(np.mean([r[cam + "_diff"] for r in still])), 3),
               "band_rows": [int(band.min()), int(band.max())],
               "band_moved": round(float(np.mean(sm)), 3), "band_still": round(float(np.mean(ss)), 3),
               "n_moved": len(moved), "n_still": len(still)}
        report[cam] = res
        print(res)
    for r in rows:
        report["rows"].append({k: v for k, v in r.items() if not k.endswith("_rows")})
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(report, f, indent=1)
    if not a.no_setup:
        ad.end_frozen()
        ad.hide_subject(False)
    print("saved", out)


if __name__ == "__main__":
    main()
