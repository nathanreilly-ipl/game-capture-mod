"""Does RDR2's population add and take away people while a take steps, and do the session's `keep` and
`density 0` stop it (Saint Denis street wagons take, 2026-12-05: a woman about 40-45 m out gone at clip
frame 65 in four cameras; in the takes whose obstacle list was whole, 0-3 people appeared or vanished 30-38 m
out in each take of 120 clip frames)?

At a take's location, frozen on its first shot as a take is (the adapter's begin_frozen), after --preroll
steps, --before steps as they are, then the run's mode (none; density: the multipliers at 0; keep: density
and keep; wander: keep sending the walkers off again), then --steps time steps of 1/30 s: the
people, animals and vehicles within --reach m, listed twice per step and joined by position (a listing can
lose a block of people for one call: VISUAL_CHECKS E2), matched step to step by kind and nearest position
(within 1.5 m). Per step who went and who came, with the distance from the rig; per person how far they
moved, per kind (does making them the session's own stop the walkers, as it did in GTA V, gtave-025?), and
how many people sit or crouch (box half height under 0.75 m: do they stand up?).

    uv run --project . python -m adapters.rdr2.probes.keep_probe --take <take dir> --runs none,keep,wander \
        [--locations <pool>/locations.json] [--steps 120] [--reach 60]

Prints a line per step with changes and a summary per run; writes report.json under
out/probes/rdr2_keep/<stamp>/.
"""
import argparse
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
from adapters.rdr2.adapter import RDR2Adapter  # noqa: E402
from capture import locations  # noqa: E402
from capture import paths as capture_paths  # noqa: E402
from tools import npc_tracks  # noqa: E402

MATCH_M = 1.5     # one step moves a walker a few centimetres, a cart under a metre
SAME_M = 0.3      # two listings of one entity within a step


def census(ad, centre, reach):
    """[(kind, xyz, half height)] from two listings joined by position."""
    got = []
    for _ in range(2):
        for o in ad.obstacles(centre, reach):
            p = np.asarray(o["center"], float)
            if not any(k == o["kind"] and np.linalg.norm(q - p) < SAME_M for k, q, _ in got):
                got.append((o["kind"], p, float(o["half"][2])))
    return got


def match(before, after):
    """Pairs (i, j, metres) by kind and nearest position within MATCH_M; the rest went or came."""
    pairs, used = [], set()
    for i, (k, p, _) in enumerate(before):
        best = None
        for j, (k2, q, _) in enumerate(after):
            if k2 == k and j not in used:
                d = float(np.linalg.norm(q - p))
                if d <= MATCH_M and (best is None or d < best[0]):
                    best = (d, j)
        if best is not None:
            used.add(best[1])
            pairs.append((i, best[1], best[0]))
    went = [i for i in range(len(before)) if i not in {a for a, _, _ in pairs}]
    came = [j for j in range(len(after)) if j not in used]
    return pairs, went, came


def phase(ad, centre, a, steps, label, prev):
    """steps time steps with a census after each: (rows, moved per kind, last census)."""
    rows, moved = [], {"human": [], "animal": [], "vehicle": []}
    dist = lambda p: round(float(np.linalg.norm((p - centre)[:2])), 1)  # noqa: E731
    for k in range(1, steps + 1):
        ad.advance(1 / 30)
        cur = census(ad, centre, a.reach)
        pairs, went, came = match(prev, cur)
        row = {"step": k, "count": len(cur), "seated": sum(1 for kd, _, h in cur if kd == "human" and h < 0.75),
               "went": [(prev[i][0], dist(prev[i][1])) for i in went], "came": [(cur[j][0], dist(cur[j][1])) for j in came]}
        for i, j, d in pairs:
            moved[prev[i][0]].append(d)
        rows.append(row)
        if went or came:
            print("%s step %3d: %d listed; went %s; came %s" % (label, k, len(cur), row["went"], row["came"]), flush=True)
        prev = cur
    return rows, moved, prev


def summary(rows, moved, a):
    inside = a.reach - 3.0     # changes at the reach's edge are people walking in and out
    went_in = [w for r in rows for w in r["went"] if w[1] < inside]
    came_in = [c for r in rows for c in r["came"] if c[1] < inside]
    out = {"humans_went_inside": sum(1 for w in went_in if w[0] == "human"),
           "humans_came_inside": sum(1 for c in came_in if c[0] == "human"),
           "others_went_inside": sum(1 for w in went_in if w[0] != "human"),
           "others_came_inside": sum(1 for c in came_in if c[0] != "human"),
           "inside_m": inside, "listed_first_last": [rows[0]["count"], rows[-1]["count"]],
           "seated_first_last": [rows[0]["seated"], rows[-1]["seated"]]}
    for kind, ds in moved.items():   # share of matched entities moving over 1 cm a step (0.3 m/s)
        out["moving_" + kind] = round(float(np.mean([d > 0.01 for d in ds])), 3) if ds else None
    return out


def run(ad, take, loc, view, centre, a, mode):
    """mode: none, density (multipliers at 0), keep (density and keep), wander (keep with walkers sent off)."""
    ad.settings["keep_radius"] = 0.0          # the probe sends the commands itself, after a phase without them
    ad.go_to(loc["position"], loc["facing_deg"])
    ad.set_clock(a.clock)
    ad.hide_subject(True)
    ad.begin_frozen(view)
    rep = {"mode": mode}
    try:
        for _ in range(a.preroll):
            ad.advance(1 / 30)
        prev = census(ad, centre, a.reach)
        rows, moved, prev = phase(ad, centre, a, a.before, mode + " before", prev)
        rep["before"] = summary(rows, moved, a)
        p = view["pos"]
        if mode in ("density", "keep", "wander"):
            ad.sess.cmd("density", 0)
        if mode in ("keep", "wander"):
            r = ad.sess.cmd("keep", "%.3f %.3f %.3f 150 %d" % (p[0], p[1], p[2], 1 if mode == "wander" else 0))
            rep["kept"] = {k: r.get(k) for k in ("kept_people", "kept_animals", "kept_vehicles", "owned", "walking", "wandering")}
        rows, moved, prev = phase(ad, centre, a, a.steps, mode, prev)
        rep["after"] = summary(rows, moved, a)
        rep["steps"] = rows
        print("%s: before %s\n%s: after %s; kept %s" % (mode, rep["before"], mode, rep["after"], rep.get("kept")), flush=True)
    finally:
        ad.end_frozen()
        if mode in ("keep", "wander"):
            print("released: %s" % ad.sess.cmd("keep", "release").get("released"), flush=True)
        if mode != "none":
            ad.sess.cmd("density", 1)
        ad.sess.cmd("wait", 120)              # the run of 2026-12-05 08:21 hung right after a release
        print("alive after the release: %s" % ad.sess.cmd("state").get("game_timer"), flush=True)
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--take", required=True)
    ap.add_argument("--locations", default=capture_paths.LOCATIONS)
    ap.add_argument("--runs", default="none,wander", help="modes in order: none, density, keep, wander")
    ap.add_argument("--before", type=int, default=10, help="steps measured before the mode is applied")
    ap.add_argument("--preroll", type=int, default=45)
    ap.add_argument("--steps", type=int, default=120)
    ap.add_argument("--reach", type=float, default=60.0)
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--label", default="")
    a = ap.parse_args(argv)
    out = os.path.join(capture_paths.OUT, "probes", "rdr2_keep", time.strftime("%Y%m%d_%H%M%S") + ("_" + a.label if a.label else ""))
    os.makedirs(out)
    take = json.load(open(os.path.join(a.take, "take.json"), encoding="utf-8"))
    shots = json.load(open(os.path.join(a.take, "shots.json"), encoding="utf-8"))
    view = shots["steps"][0]["shots"][0]
    centre, _ = npc_tracks.rig_reach(a.take)
    centre = np.asarray(centre, float)
    ad = RDR2Adapter()
    for i in range(60):                     # the heartbeat can pause for a few seconds just after the start
        try:
            ad.ensure_ready(restart=False)
            break
        except Exception:                   # noqa: BLE001 -- AdapterError until the loader beats again
            if i == 59:
                raise
            time.sleep(2)
    ad.open()
    report = {"take": a.take, "centre": centre.tolist(), "reach_m": a.reach, "runs": []}
    try:
        loc = locations.get(a.locations, take["location"]["id"])
        for mode in a.runs.split(","):
            report["runs"].append(run(ad, take, loc, view, centre, a, mode))
            with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
                json.dump(report, f, indent=1, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))
    finally:
        ad.close()
    for r in report["runs"]:
        print("%-8s before %s\n%-8s after  %s" % (r["mode"], r.get("before"), r["mode"], r.get("after")))
    print("report: %s" % os.path.join(out, "report.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
