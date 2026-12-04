"""People followed by handle through a take's own time steps, without pictures (witcher3-046, -043):
whether people who stand still jump in one step (a root that snaps a few centimetres: the game ticking
far-away people seldom and catching up at once?) and how walkers that meet behave (stop, turn, overlap).

The place, clock, the take's step pose (prepare_take from its shots.json), the subject hidden and
parked as for a take, the world held at the take's first shot; then --steps time steps of 1/fps as a
take makes them (the camera turning round in each, setting step_spin), and after each step the people
within --radius of the rig's centre, by handle (cm_watch / cm_watched: position and heading).
--animtick B,D first writes every person's overrideBudgetedTickDistance = B and
overrideDisableTickDistance = D (cm_animtick), to see whether the engine's tick budget by distance is
what moves still people in jumps.

    uv run --project . python -m adapters.witcher3.probes.still_snap_probe --shots <take>/shots.json
        [--steps 150] [--radius 45] [--animtick 1000,1000] [--presence 0|1] [--tag name]

Novigrad Docks, the round-9 take's shots, 2026-12-04: as a take, 150 steps, 20 still people, no jump
(round 9's n:31, 7.5 cm at 35.6 m in one step, was not seen again); player shown, 300 steps, 12 still,
no jump; reactions to the player: none in either (adapter docstring, Player).

Writes out/probes/witcher3/still_snap/<tag>.json (per person: distance, path, steps over 2 cm while
otherwise still; pairs of walkers nearer than 0.5 m; walkers that stop) and prints a summary.
"""
import argparse
import json
import math
import os
import time

from capture import adapters_registry, paths as capture_paths
from capture import locations as locs

STILL_MEDIAN_M = 0.003   # a person whose median step is under this stands (or sits) still
JUMP_M = 0.02            # a step longer than this between two quiet ones: a jump (0.6 m/s at 1/30 s)
QUIET_M = 0.005
WALK_M_S = 0.4
OVERLAP_M = 0.5


def off_player(q, player):
    """Degrees between where a person faces (the game's heading: forward = (-sin h, cos h)) and the player."""
    h = math.radians(q[3])
    fx, fy = -math.sin(h), math.cos(h)
    tx, ty = player[0] - q[0], player[1] - q[1]
    d = math.hypot(tx, ty) or 1e-9
    return math.degrees(math.acos(max(-1.0, min(1.0, (fx * tx + fy * ty) / d))))


def analyse(tracks, dt, centre, player=None):
    people, jumps, pairs, stops = [], [], [], []
    for k, ps in tracks.items():
        good = [q for q in ps if q]
        if len(good) < 3:
            continue
        steps = [math.hypot(b[0] - a[0], b[1] - a[1]) if a and b else None for a, b in zip(ps, ps[1:])]
        st = sorted(s for s in steps if s is not None)
        med = st[len(st) // 2]
        dist = math.hypot(good[0][0] - centre[0], good[0][1] - centre[1])
        still = med < STILL_MEDIAN_M
        # a jump: one step over JUMP_M between two steps under QUIET_M (someone setting off is not one)
        pj = [(i + 1, round(steps[i], 3)) for i in range(1, len(steps) - 1)
              if None not in steps[i - 1:i + 2] and steps[i] > JUMP_M and steps[i - 1] < QUIET_M and steps[i + 1] < QUIET_M]
        jumps += [{"person": k, "distance_m": round(dist, 1), "step": i, "jump_m": s} for i, s in pj]
        sp = [s / dt if s is not None else None for s in steps]
        walker = any(s is not None and s >= WALK_M_S for s in sp)
        if walker:
            for n in range(1, len(sp) - 2):
                if None in sp[n - 1:n + 3]:
                    continue
                if sp[n - 1] >= WALK_M_S and max(sp[n:n + 3]) < 0.15:
                    stop = {"person": k, "step": n, "distance_m": round(dist, 1)}
                    if player:
                        q = ps[n + 1]
                        later = [off_player(x, player) for x in ps[n + 1:n + 61] if x]
                        stop.update({"from_player_m": round(math.hypot(q[0] - player[0], q[1] - player[1]), 2),
                                     "off_player_deg": round(off_player(q, player)),
                                     "min_off_player_deg_2s": round(min(later))})
                    stops.append(stop)
                    break
        people.append({"person": k, "distance_m": round(dist, 1), "still": still, "walker": walker,
                       "median_step_m": round(med, 4), "path_m": round(sum(s for s in steps if s), 3), "jumps": pj})
    keys = list(tracks)
    n = max(len(v) for v in tracks.values())
    for i in range(n):
        for a in range(len(keys)):
            for b in range(a + 1, len(keys)):
                pa, pb = tracks[keys[a]][i], tracks[keys[b]][i]
                if pa and pb and abs(pa[2] - pb[2]) < 1.0:
                    d = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
                    if d < OVERLAP_M:
                        pairs.append({"step": i, "people": [keys[a], keys[b]], "distance_m": round(d, 3)})
    return people, jumps, pairs, stops


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", required=True)
    ap.add_argument("--location", default="witcher3-novigrad-docks-001")
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--steps", type=int, default=150)
    ap.add_argument("--radius", type=float, default=45.0)
    ap.add_argument("--animtick", default="", help="budget,disable: every person's tick distances written first")
    ap.add_argument("--presence", type=int, default=-1, help="0/1: the player's presence broadcast (default: as cm_park leaves it)")
    ap.add_argument("--show-player", action="store_true",
                    help="a positive control: the player shown again (not a ghost: setting ghost false) and his presence "
                         "broadcast on, the world held and stepped as in a take")
    ap.add_argument("--no-goto", action="store_true", help="stay where the game is (a second run at the same place)")
    ap.add_argument("--set", action="append", default=[], help="adapter setting key=json")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    a = ap.parse_args()
    settings = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        settings[k] = json.loads(v)
    shots = json.load(open(a.shots))
    fps = float(shots.get("fps") or 30)
    dt = 1.0 / fps
    first = shots["steps"][0]["shots"][0]
    allp = [s["pos"] for st in shots["steps"] for s in st["shots"]]
    centre = [sum(p[i] for p in allp) / len(allp) for i in range(3)]
    ad = adapters_registry.get("witcher3")(settings)
    ad.ensure_ready(restart=False)
    ad.open()
    loc = locs.get(os.path.join(capture_paths.OUT, "locations", "locations.json"), a.location)
    if not a.no_goto:
        ad.enter_place(loc.get("place"))
        ad.go_to(loc["position"], loc.get("facing_deg", 0.0))
        ad.set_clock(a.clock)
    ad.prepare_take(shots)
    tracks = {}
    t0 = time.time()
    try:
        ad.hide_subject(True)
        ad.begin_frozen(first)
        if a.show_player:
            ad.sess.cmd("hide", 0)
            ad.sess.cmd("presence", 1)
        player = [float(v) for v in ad.sess.state()["player"].split(",")]
        if a.presence in (0, 1):
            ad.sess.cmd("presence", a.presence)
        if a.animtick:
            b, d = (float(v) for v in a.animtick.split(","))
            r = ad.sess.cmd("animtick", centre[0], centre[1], centre[2], a.radius + 20, b, d, 1, timeout=20)
            print("animtick:", r.status, r.data[:3], flush=True)
        r = ad.sess.cmd("watch", centre[0], centre[1], centre[2], a.radius, timeout=20)
        n = 0

        def read(i):
            for line in ad.sess.cmd("watched", timeout=20).data:
                k, rest = line.split(" ", 1)
                parts = rest.split()
                q = None if rest == "gone" else [float(v) for v in parts[0].split(",")] + [float(parts[1])]
                tracks.setdefault(k, [None] * i)
                tracks[k].append(q)

        read(0)
        times = []
        for i in range(a.steps):
            got = ad.advance(dt)
            times.append(got["advanced_s"])
            read(i + 1)
            n += 1
            if i % 10 == 0:
                print("step", i, "advanced", round(got["advanced_s"], 5), "people", len(tracks),
                      "wall", round(time.time() - t0, 1), flush=True)
        ad.end_frozen()
    finally:
        try:
            ad.hide_subject(False)
        except Exception as e:  # noqa: BLE001
            print("unhide:", e)
    people, jumps, pairs, stops = analyse(tracks, dt, centre, player)
    out = os.path.join(capture_paths.OUT, "probes", "witcher3", "still_snap")
    os.makedirs(out, exist_ok=True)
    rep = {"tag": a.tag, "location": a.location, "steps": a.steps, "dt": dt, "animtick": a.animtick,
           "presence": a.presence, "show_player": a.show_player, "player": player, "settings": settings, "centre": centre, "radius": a.radius,
           "step_s": [min(times), max(times)] if times else None, "wall_s": round(time.time() - t0, 1),
           "people": len(people), "still": sum(p["still"] for p in people), "walkers": sum(p["walker"] for p in people),
           "with_jumps": len({j["person"] for j in jumps}), "jumps": jumps, "overlaps": pairs, "stops": stops,
           "by_person": people, "tracks": tracks}
    with open(os.path.join(out, a.tag + ".json"), "w") as f:
        json.dump(rep, f)
    print(json.dumps({k: v for k, v in rep.items() if k not in ("by_person", "tracks", "overlaps")}, indent=1))
    print("overlap steps:", len(pairs), "pairs:", sorted({tuple(p["people"]) for p in pairs}))


if __name__ == "__main__":
    main()
