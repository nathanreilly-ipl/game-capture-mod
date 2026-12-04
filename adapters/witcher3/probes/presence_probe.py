"""Whether people react to the hidden player through the game's presence events (witcher3-043): the player
broadcasts PlayerPresenceAction (10 m) and PlayerPresenceActionFar (20 m), on which people stop, look at him
and comment, seen or not. The player parked as a ghost at a location as for a take (hide_subject), the world
held, then stepped for --seconds in steps of --step with the broadcast on and off in turn (cm_presence),
--rounds times each; per run the people within 14 m followed by handle (cm_watch): how many came within
10 m, how many walked, and how many walkers stopped dead within 10 m of the spot (StopAndComment's mark).
Counters on the game's reaction tasks (CBTTaskCondReactionEvent, CBTCondIsActionTargetPlayer) stayed at 0
even with the player visible in free play (2026-12-04): the reaction runs where scripts do not see it.

    uv run --project . python -m adapters.witcher3.probes.presence_probe [--location witcher3-novigrad-docks-001]
        [--seconds 10] [--step 0.5] [--rounds 3]

Writes out/probes/witcher3/presence/<tag>.json.
"""
import argparse
import json
import math
import os
import time

from capture import adapters_registry, paths as capture_paths
from capture import locations as locs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", default="witcher3-novigrad-docks-001")
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--step", type=float, default=0.5)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    a = ap.parse_args()
    ad = adapters_registry.get("witcher3")({})
    ad.ensure_ready(restart=False)
    ad.open()
    loc = locs.get(os.path.join(capture_paths.OUT, "locations", "locations.json"), a.location)
    ad.enter_place(loc.get("place"))
    ad.go_to(loc["position"], loc.get("facing_deg", 0.0))
    ad.set_clock("12:00")
    p = [float(v) for v in loc["position"]]
    h = math.radians(loc.get("facing_deg", 0.0))
    fwd = [-math.sin(h), math.cos(h), -0.2]
    shot = {"pos": [p[0], p[1], p[2] + 2.0], "fwd": fwd, "up": [0.0, 0.0, 1.0], "vfov_deg": 60.0}
    runs = []
    try:
        ad.hide_subject(True)
        ad.begin_frozen(shot)
        for r in range(a.rounds):
            for on in (1, 0):
                ad.sess.cmd("presence", on)
                ad.sess.cmd("watch", p[0], p[1], p[2], 14.0)
                tracks = {}
                for _ in range(int(round(a.seconds / a.step))):
                    ad.advance(a.step)
                    for line in ad.sess.cmd("watched", timeout=20).data:
                        k, rest = line.split(" ", 1)
                        tracks.setdefault(k, []).append(None if rest == "gone" else [float(v) for v in rest.split()[0].split(",")])
                stops, walkers, near = 0, 0, 0
                for k, ps in tracks.items():
                    ps = [q for q in ps if q]
                    if len(ps) < 3:
                        continue
                    sp = [math.hypot(b[0] - c[0], b[1] - c[1]) / a.step for c, b in zip(ps, ps[1:])]
                    dist = [math.hypot(q[0] - p[0], q[1] - p[1]) for q in ps[1:]]
                    if min(dist) <= 10.0:
                        near += 1
                    if max(sp) < 0.4:
                        continue
                    walkers += 1
                    # a walker who stops (under 0.05 m/s for 2 steps or more after walking) within 10 m of the spot
                    for n in range(1, len(sp) - 1):
                        if sp[n - 1] >= 0.4 and sp[n] < 0.05 and sp[n + 1] < 0.05 and dist[n] <= 10.0:
                            stops += 1
                            break
                run = {"round": r, "presence": on, "people": len(tracks), "within_10m": near, "walkers": walkers,
                       "stopped_within_10m": stops}
                print(json.dumps(run), flush=True)
                runs.append(run)
        ad.end_frozen()
    finally:
        ad.hide_subject(False)
    out = os.path.join(capture_paths.OUT, "probes", "witcher3", "presence")
    os.makedirs(out, exist_ok=True)
    json.dump({"location": a.location, "seconds": a.seconds, "step": a.step, "runs": runs},
              open(os.path.join(out, a.tag + ".json"), "w"), indent=1)


if __name__ == "__main__":
    main()
