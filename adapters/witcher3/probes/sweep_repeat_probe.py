"""A stretch of a sweep captured twice at one held instant: what of its pose-to-pose change is the
renderer (differs between the two passes) and what is the view (the same in both)?

    uv run --project . python -m adapters.witcher3.probes.sweep_repeat_probe --shots <take>/shots.json
        --location <id> [--poses 70-90] [--clock 12:00] [--tag name]

The open sweep findings of The Witcher 3 (witcher3-018: sweep roughness at Mulbrydale and Crookback,
parallax or flicker; 026: brightness jitter at the docks; 027: one pose of the Crookback sweep with
smeared water) ask whether neighbouring poses of a sweep differ by more than their views do. A
sweep is one held instant, so the same poses captured again in the same held world must give the
same pictures but for the renderer's own variation (path tracing noise, the denoiser's history after
the cut). The probe sets up as a take does (place, clock, the subject hidden, the world held at the
first pose), captures the poses in order (pass A), then the same poses again (pass B), each with the
adapter's settle, and prints per pose and over the stretch (frames at 480x270, levels of 255, as
tools/sweep_flicker.py):

    repeat      mean |A - B|: the renderer's own variation at that pose (the floor)
    roughness   mean |A[i] - (A[i-1] + A[i+1]) / 2|: what tools/sweep_flicker.py reports (view + renderer)
    bright_d2   the same second difference of each frame's mean brightness (brightness jitter), in A and
                in B, and the brightness difference A - B per pose

A pose whose repeat stands out from its neighbours' changed between the passes (a smear, history not
settled); roughness well above the repeat floor that is the same in both passes is the view
(parallax, view-dependent reflections), which a real camera moved along the path would show too.
Saves A, B and |A-B| (x8) per pose under out/probes/witcher3/sweep_repeat/<tag>/.
"""
import argparse
import json
import os
import time

import numpy as np
from PIL import Image

from capture import adapters_registry, paths as capture_paths
from capture import locations as locs

SIZE = (480, 270)


def small(p):
    return np.asarray(Image.open(p).convert("L").resize(SIZE, Image.BILINEAR), np.float32)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", required=True)
    ap.add_argument("--location", required=True)
    ap.add_argument("--poses", default="70-90", help="first-last pose index (0-based, in the sweep's order)")
    ap.add_argument("--camera", default="near_sweep")
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--set", action="append", default=[], help="adapter setting key=json")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    a = ap.parse_args()
    settings = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        settings[k] = json.loads(v)
    out = os.path.join(capture_paths.OUT, "probes", "witcher3", "sweep_repeat", a.tag)
    os.makedirs(out, exist_ok=True)
    shots = json.load(open(a.shots))
    sweep = [s for st in shots["steps"] for s in st["shots"] if a.camera in s["name"]]
    lo, hi = (int(v) for v in a.poses.split("-"))
    poses = list(range(max(0, lo), min(len(sweep) - 1, hi) + 1))
    ad = adapters_registry.get("witcher3")(settings)
    ad.ensure_ready(restart=False)
    ad.open()
    loc = locs.get(os.path.join(capture_paths.OUT, "locations", "locations.json"), a.location)
    ad.enter_place(loc.get("place"))
    ad.go_to(loc["position"], loc.get("facing_deg", 0.0))
    ad.set_clock(a.clock)
    ad.prepare_take({"steps": [{"shots": [sweep[i] for i in poses]}]})
    files = {"A": {}, "B": {}}
    try:
        ad.hide_subject(True)
        ad.begin_frozen(sweep[poses[0]])
        t0 = ad.instant()
        for pas in ("A", "B"):
            for i in poses:
                ad.set_camera(sweep[i])
                p = os.path.join(out, "%s_%03d.bmp" % (pas, i))
                ad.capture(p, None)
                files[pas][i] = p
            print("pass", pas, "done", flush=True)
        held = ad.instant() - t0
        ad.end_frozen()
    finally:
        ad.hide_subject(False)
    A = {i: small(files["A"][i]) for i in poses}
    B = {i: small(files["B"][i]) for i in poses}
    rows = []
    for i in poses:
        r = {"pose": i, "repeat": round(float(np.abs(A[i] - B[i]).mean()), 3),
             "bright_A_minus_B": round(float(A[i].mean() - B[i].mean()), 3)}
        if i - 1 in A and i + 1 in A:
            for pas, F in (("A", A), ("B", B)):
                r["roughness_" + pas] = round(float(np.abs(F[i] - (F[i - 1] + F[i + 1]) / 2).mean()), 3)
                r["bright_d2_" + pas] = round(float(F[i].mean() - (F[i - 1].mean() + F[i + 1].mean()) / 2), 3)
        rows.append(r)
        Image.fromarray(np.clip(np.abs(A[i] - B[i]) * 8, 0, 255).astype(np.uint8)).save(os.path.join(out, "diff_%03d.png" % i))
    inner = [r for r in rows if "roughness_A" in r]
    rep = {"location": a.location, "poses": [poses[0], poses[-1]], "engine_s_while_held": round(held, 6),
           "repeat_mean": round(float(np.mean([r["repeat"] for r in rows])), 3),
           "repeat_max": max(rows, key=lambda r: r["repeat"]),
           "roughness_A": round(float(np.mean([r["roughness_A"] for r in inner])), 3),
           "roughness_B": round(float(np.mean([r["roughness_B"] for r in inner])), 3),
           "brightness_jitter_A": round(float(np.sqrt(np.mean([r["bright_d2_A"] ** 2 for r in inner]))), 4),
           "brightness_jitter_B": round(float(np.sqrt(np.mean([r["bright_d2_B"] ** 2 for r in inner]))), 4),
           "brightness_repeat_rms": round(float(np.sqrt(np.mean([r["bright_A_minus_B"] ** 2 for r in rows]))), 4),
           "rows": rows}
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(rep, f, indent=1)
    for r in rows:
        print(r)
    print({k: v for k, v in rep.items() if k != "rows"})
    print("saved", out)


if __name__ == "__main__":
    main()
