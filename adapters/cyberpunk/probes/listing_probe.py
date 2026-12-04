"""Does the obstacles listing see everyone? (QC cyberpunk-037: at the Cherry Blossom Market the list at
clip frame 1 had 25 things, after the first step 39, though camera 00's frame 1 shows the people.)

At a take's location, as the take loop does it: the take's cameras prepared, the subject hidden and the
world held (begin_frozen: the exposure metered), then the people and vehicles within --radius m of the
rig centre listed after each action in --actions:
  list            list again at once
  wait<N>         N frames held
  step            one 1/30 s step at the current pose (no shot taken since the pose was set)
  stepm           one step after a shot (the adapter steps at the metered view)
  first           the camera set to the take's first shot
  shot            one shot (so the next step is a stepm)

    uv run --project . python -m adapters.cyberpunk.probes.listing_probe <take dir>
        [--actions list,wait30,wait300,step,list,shot,stepm,step] [--radius 40]
"""
import argparse
import json
import os
import sys

import numpy as np

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--actions", default="list,wait30,list,wait300,step,list,step,first,shot,stepm,stepm,step")
    ap.add_argument("--radius", type=float, default=40.0)
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    centre = shots["placement"]["rig_center_world"]
    first = shots["steps"][0]["shots"][0]
    over = {k: json.loads(v) for k, v in (kv.split("=", 1) for kv in a.set)}
    ad = CyberpunkAdapter(over)
    ad.ensure_ready(restart=False)
    ad.open()
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_listing")
    os.makedirs(out, exist_ok=True)
    loc = tk["location"]
    rows, prev = [], None
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        ad.begin_frozen(first)
        for act in a.actions.split(","):
            if act.startswith("wait"):
                ad.wait_frames(int(act[4:]))
            elif act in ("step", "stepm"):
                ad.advance(1 / 30.0)
            elif act == "first":
                ad.set_camera(first)
            elif act.startswith("shot"):
                n = int(act[4:] or 120)
                ad.capture(os.path.join(out, "%s_%02d.bmp" % (loc["id"], len(rows))), n)
            obs = ad.obstacles(centre, a.radius)
            c = np.array([o["center"] for o in obs]) if obs else np.zeros((0, 3))
            new = gone = 0
            if prev is not None and len(prev) and len(c):
                new = int(sum(np.min(np.linalg.norm(prev - x, axis=1)) > 1.0 for x in c))
                gone = int(sum(np.min(np.linalg.norm(c - x, axis=1)) > 1.0 for x in prev))
            st = ad.sess.state or {}
            row = {"action": act, "count": len(obs), "humans": sum(o["kind"] == "human" for o in obs),
                   "new": new, "gone": gone, "sim_time": st.get("sim_time"), "query": st.get("obstacle_query")}
            print(json.dumps(row), flush=True)
            rows.append(row)
            prev = c
    finally:
        ad.close()
    with open(os.path.join(out, "report_%s.json" % loc["id"]), "w") as f:
        json.dump(rows, f, indent=1)


if __name__ == "__main__":
    main(sys.argv[1:])
