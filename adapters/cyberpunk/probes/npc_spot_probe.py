"""Do people react to the player's spot? (AGENTS.md section 1, "The player does not exist for the scene"; QC
round 9, cyberpunk-056: a walker at Badlands slowing from 2.65 to 1.18 m/s and turning within 1.3 m of the
spot the player was parked under.)

At a saved location, the world held and then stepped by 1/30 s many times (no shots, so steps are quick),
with the people around listed after every step, under conditions taken in turn:

  stand   the player standing at the spot, visible (what people would react to)
  park    the player parked park_depth under the spot, as a take does
  ghost   parked, and hidden from characters (SetInvisible) with the crowd's avoidance of the player off
          (CrowdMovement CAPlayerDistanceThresholdFront/Back 0, PlayerObstaclesMass 0)

Between runs the world runs --between seconds so people move on. Per walker that comes within --near metres
(horizontally) of the spot: its closest approach, its speed before and while near, its turn while near; and
the walkers that slow by over half while near ("slowed").

    uv run --project . python -m adapters.cyberpunk.probes.npc_spot_probe --location <id> [--runs stand,park,ghost]
        [--steps 150] [--near 4] [--radius 20] [--between 20]
"""
import argparse
import json
import math
import os
import sys
import time

import numpy as np

from capture import locations, paths as capture_paths

from ..adapter import CyberpunkAdapter

GHOST_OPTIONS = {"CrowdMovement CAPlayerDistanceThresholdFront": 0.0, "CrowdMovement CAPlayerDistanceThresholdBack": 0.0,
                 "CrowdMovement PlayerObstaclesMass": 0.0}


def run_once(ad, cond, spot, steps, radius):
    st = ad.sess.cmd("state")
    ad.sess.cmd("hud", 0)
    ad.sess.cmd("freeze")
    ad.sess.cmd("wait", 5)
    ad.frozen = True
    if cond in ("park", "ghost"):
        ad._park()
        ad.subject_hidden = True
    if cond == "ghost":
        ad.eval("Game.GetPlayer():SetInvisible(true) return 'ok'")
        for k, v in GHOST_OPTIONS.items():
            cat, key = k.split(" ", 1)
            ad.sess.cmd("option", "set %s %s %s" % (cat, key, v))
    ad._hold_clock(True)
    frames = []
    try:
        for n in range(steps + 1):
            if n:
                ad.advance(1.0 / 30)
            obs = ad.obstacles(spot, radius)
            frames.append({"step": n, "people": [[round(float(c), 3) for c in o["center"]] for o in obs if o["kind"] == "human"]})
    finally:
        ad._hold_clock(False)
        if cond == "ghost":
            ad.eval("Game.GetPlayer():SetInvisible(false) return 'ok'")
        ad.sess.cmd("unpark")
        ad.sess.cmd("unfreeze")
        ad.sess.cmd("hud", 1)
        ad.subject_hidden = False
        ad.frozen = False
    return frames


def link(frames, gate=0.35):
    """Tracks from per-step lists of centres (the listing has no stable ids): each centre joins the track
    whose last centre is nearest, within gate metres (a walker moves under 0.1 m per 1/30 s step)."""
    tracks = []
    for f in frames:
        free = list(range(len(tracks)))
        for c in f["people"]:
            best, bd = None, gate
            for t in free:
                if tracks[t][-1][0] < f["step"] - 3:
                    continue
                d = math.dist(tracks[t][-1][1][:2], c[:2])
                if d < bd:
                    best, bd = t, d
            if best is None:
                tracks.append([(f["step"], c)])
            else:
                tracks[best].append((f["step"], c))
                free.remove(best)
    return tracks


def summarise(frames, spot, near):
    walkers = []
    for i, pts in enumerate(link(frames)):
        if len(pts) < 20:
            continue
        p = np.array([q for _, q in pts])
        moved = float(np.linalg.norm(p[-1, :2] - p[0, :2]))
        if moved < 0.5:
            continue
        d = np.linalg.norm(p[:, :2] - np.asarray(spot[:2]), axis=1)
        if d.min() > near:
            continue
        v = np.linalg.norm(np.diff(p[:, :2], axis=0), axis=1) * 30
        k = int(d.argmin())
        inside = d[1:] <= near
        far = ~inside
        sp_far = float(np.median(v[far])) if far.any() else None
        sp_near = float(np.median(v[inside])) if inside.any() else None
        hd = np.degrees(np.arctan2(np.diff(p[:, 1]), np.diff(p[:, 0])))
        turn = None
        idx = np.nonzero(inside & (v > 0.2))[0]
        if len(idx) > 1:
            turn = float(abs(((hd[idx[-1]] - hd[idx[0]]) + 180) % 360 - 180))
        walkers.append({"id": i, "closest_m": round(float(d.min()), 2), "at_step": pts[k][0], "speed_far": sp_far and round(sp_far, 2),
                        "speed_near": sp_near and round(sp_near, 2), "turn_near_deg": turn and round(turn, 1),
                        "slowed": bool(sp_far and sp_near is not None and sp_near < 0.5 * sp_far)})
    return walkers


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", required=True)
    ap.add_argument("--runs", default="stand,park,ghost")
    ap.add_argument("--steps", type=int, default=150)
    ap.add_argument("--near", type=float, default=4.0)
    ap.add_argument("--radius", type=float, default=20.0)
    ap.add_argument("--between", type=float, default=20.0)
    ap.add_argument("--no-go", action="store_true")
    a = ap.parse_args(argv)
    loc = locations.get(capture_paths.LOCATIONS, a.location)
    spot = [float(v) for v in loc["position"]]
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_npc_spot", "%s_%s" % (a.location, time.strftime("%Y%m%d_%H%M%S")))
    os.makedirs(out, exist_ok=True)
    ad = CyberpunkAdapter({"accumulate": 1})
    ad.ensure_ready(restart=False)
    ad.open()
    report = {"location": a.location, "spot": spot, "near_m": a.near, "runs": []}
    try:
        if not a.no_go:
            ad.go_to(loc["position"], loc["facing_deg"])
            if loc.get("clock"):
                ad.set_clock(loc["clock"])
        for n, cond in enumerate(a.runs.split(",")):
            if n:
                time.sleep(a.between)
            t0 = time.time()
            frames = run_once(ad, cond, spot, a.steps, a.radius)
            w = summarise(frames, spot, a.near)
            rec = {"run": n, "cond": cond, "seconds": round(time.time() - t0), "people_listed": max(len(f["people"]) for f in frames),
                   "walkers_near": len(w), "slowed": sum(x["slowed"] for x in w),
                   "closest_m": sorted(x["closest_m"] for x in w), "walkers": w}
            with open(os.path.join(out, "run%02d_%s.json" % (n, cond)), "w") as f:
                json.dump({"frames": frames}, f)
            print(json.dumps({k: v for k, v in rec.items() if k != "walkers"}), flush=True)
            for x in w:
                print("   ", json.dumps(x), flush=True)
            report["runs"].append(rec)
    finally:
        ad.close()
        with open(os.path.join(out, "report.json"), "w") as f:
            json.dump(report, f, indent=1)
    print("report:", os.path.join(out, "report.json"))


if __name__ == "__main__":
    main(sys.argv[1:])
