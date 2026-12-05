"""How far the held real-time clock moves per clip frame, against the simulation (QC round 10, cyberpunk-064:
a video billboard at the Cherry Blossom Market typed its slogan in about 7 words per second of clip time).

Between steps the held clock still runs at clock_scale (1/5,000), and a clip frame of a take holds the world
76 s of real time (three cameras, 2026-12-05), so screens moved about 15 ms on top of each 33.3 ms step. With
clock_carry the step takes that off. Here: the world held as a take holds it at a take's first shot, then per
step --hold-s real seconds held and a time step of 1/fps; per step the clock's advance from the end of the step
before (real time minus the change of the plug-in's lag, read right after each step) and the simulation's.

    uv run --project . python -m adapters.cyberpunk.probes.clock_carry_probe --take <take dir> [--steps 6]
        [--hold-s 20] [--set clock_carry=false] [--no-go]
"""
import argparse
import json
import os
import sys
import time

from ..adapter import CyberpunkAdapter


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--take", required=True)
    ap.add_argument("--steps", type=int, default=6)
    ap.add_argument("--hold-s", type=float, default=20.0)
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--no-go", action="store_true")
    a = ap.parse_args(argv)
    sets = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        sets[k] = json.loads(v)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    shot = shots["steps"][0]["shots"][0]
    ad = CyberpunkAdapter(dict({"accumulate": 1, "lock_exposure": False}, **sets))
    ad.ensure_ready(restart=False)
    ad.open()
    rows = []

    def lag():
        # re-sending the hold in force re-bases the clock where it is (no jump) and rewrites the status now
        mask = ad.settings.get("clock_mask")
        r = ad.sess.cmd("rtclock", "hold %.9g" % float(ad.settings["clock_scale"]) + (" %s" % mask if mask else ""))
        return time.time(), float(r["clock_lag_ms"]) / 1000.0

    try:
        loc = tk["location"]
        if not a.no_go:
            ad.go_to(loc["position"], loc["facing_deg"])
        ad.begin_frozen(shot)
        t0, l0 = lag()
        for n in range(a.steps):
            time.sleep(a.hold_s)
            r = ad.advance(1.0 / a.fps)
            t1, l1 = lag()
            clock_s = (t1 - t0) - (l1 - l0)
            row = {"step": n + 1, "sim_s": round(r["advanced_s"], 7), "clock_s": round(clock_s, 5),
                   "clock_over_sim": round(clock_s / r["advanced_s"], 3), "real_s": round(t1 - t0, 2),
                   "clock_share": r.get("clock_share")}
            print(json.dumps(row), flush=True)
            rows.append(row)
            t0, l0 = t1, l1
    finally:
        try:
            ad.hide_subject(False)
        except Exception as e:
            print("hide_subject(False):", e)
        ad.close()
    print(json.dumps({"settings": sets, "mean_clock_over_sim": round(sum(r["clock_over_sim"] for r in rows) / len(rows), 3)}))


if __name__ == "__main__":
    main(sys.argv[1:])
