"""Do the bodies of people who stand still move through a take's time steps? Measured on their bones.

    uv run --project . python -m adapters.witcher3.probes.bone_probe [--location witcher3-novigrad-docks-001]
        [--phases s,spin3_90,run] [--blocks 12] [--per-block 5] [--radius 30] [--tag name]

QC round 7, witcher3-040 (22 of 37 people at Novigrad Docks with a path of 0.0 m; are they frozen
mannequins?). probes/idle_probe.py found with pictures that the game advances a person's animation
only while the rendered camera sees them: a fisherman's body changed 1.0-1.2 levels of 255 over 2 s
of steps from the take's step pose (he was behind it) and 6.1 with the camera on him. This probe
reads the bones instead of pictures, for everyone near the rig at once (cm_bones: the head and both
hands in world space, to 0.1 mm).

The probe sets up a take as capture/runner.py does (place, clock, the player a hidden ghost at the
rig, the world held at the step pose: the rig's centre at 1.7 m above it, facing as the location;
the pre-roll), then per phase --blocks blocks of --per-block steps of 1/30 s (or the free run), the
bones read after each block:

- s:           steps as takes took them until 2026-12-04 (from the step pose, facing one way; step_spin off);
- spin<n>_<f>: the same steps with the camera turned through n directions round the step pose's
               position, one a frame, at a vertical field of view of f degrees (step_spin [n, f]);
- look<k>:     steps with the camera at the step pose's position facing the k-th still person out of
               the step view (as found in the first phase, nearest first) the whole time;
- run:         the world let run freely (our pause off) for --per-block/30 s a block, the camera at the
               step pose.

Per person (an entity whose position moved under 2 cm over the phase: standing, sitting, working in
place): the path of the head and hands over the phase (the sum over blocks of the largest move of
the three, metres), and whether the step pose's camera (the take's) has them in view. A person
whose bones do not move in a phase is frozen in it. Prints a table and writes
out/probes/witcher3/bones/<tag>/report.json.

    uv run --project . python -m adapters.witcher3.probes.bone_probe --take <replay folder>

reads a replay's bones.jsonl (probes/replay_probe.py --bones 40) instead: the still people over the
clip, how many of them froze, and of those the ones in the view of one of the take's cameras.
"""
import argparse
import json
import math
import os
import time

import numpy as np

from capture import adapters_registry, paths as capture_paths
from capture import locations as locs

from ..session import parse_kv, vec


def bones(ad, centre, radius):
    r = ad.sess.cmd("bones", float(centre[0]), float(centre[1]), float(centre[2]), float(radius), timeout=20)
    out = []
    for line in r.data:
        e = parse_kv(line)
        out.append({k: np.array(vec(e[k])) for k in ("pos", "head", "lhand", "rhand")})
    return out


def match(prev, cur):
    """cur's entries in prev's order, by the entity position (within 0.5 m), or None."""
    out = []
    for p in prev:
        best, bd = None, 0.5
        for c in cur:
            d = float(np.linalg.norm(c["pos"] - p["pos"]))
            if d < bd:
                best, bd = c, d
        out.append(best)
    return out


def in_view(pose, q, aspect=16 / 9):
    pos, fwd, up, vfov = pose
    fwd, up = np.asarray(fwd, float), np.asarray(up, float)
    right = np.cross(fwd, up)
    v = np.asarray(q, float) - np.asarray(pos, float)
    z = float(v @ fwd)
    if z < 0.05:
        return False
    t = math.tan(math.radians(vfov / 2))
    return abs(float(v @ up)) / z < t and abs(float(v @ right)) / z < t * aspect


def from_take(folder):
    """A replay's bones.jsonl (probes/replay_probe.py --bones): per still person (the entity moved under
    2 cm over the clip) the bone path over the clip, whether any of the take's cameras sees them, and
    how many are frozen (bones under 2 mm)."""
    rows = [json.loads(l) for l in open(os.path.join(folder, "bones.jsonl")) if l.strip()]
    rows.sort(key=lambda r: r["frame"])
    seq = [[{k: np.array(vec(e[k])) for k in ("pos", "head", "lhand", "rhand")} for e in map(parse_kv, r["people"])] for r in rows]
    cams = []
    rp = os.path.join(folder, "replay.json")
    if os.path.exists(rp):
        sh = json.load(open(json.load(open(rp))["shots"]))
        seen_pose = set()
        for st in sh["steps"]:
            for s in st["shots"]:
                k = tuple(np.round(s["pos"], 3)) + tuple(np.round(s["fwd"], 4))
                if k not in seen_pose:
                    seen_pose.add(k)
                    cams.append((s["pos"], s["fwd"], s["up"], s["vfov_deg"]))
    start = seq[0]
    track = [start] + [match(start, cur) for cur in seq[1:]]
    people = []
    for i, p in enumerate(start):
        ps = [t[i] for t in track]
        if any(q is None for q in ps) or float(np.linalg.norm(ps[-1]["pos"] - p["pos"])) >= 0.02:
            continue
        path = sum(max(float(np.linalg.norm(b[k] - c[k])) for k in ("head", "lhand", "rhand")) for c, b in zip(ps, ps[1:]))
        people.append({"pos": [round(float(v), 3) for v in p["pos"]], "path_m": round(path, 4),
                       "in_a_camera": any(in_view(c, p["head"]) for c in cams)})
    seen = [q for q in people if q["in_a_camera"]]
    rep = {"clip_frames": len(rows), "still": len(people), "frozen": sum(q["path_m"] < 0.002 for q in people),
           "still_in_a_camera": len(seen), "frozen_in_a_camera": sum(q["path_m"] < 0.002 for q in seen),
           "median_path_m": round(float(np.median([q["path_m"] for q in people])), 4) if people else None,
           "people": people}
    print("%s: %d clip frames, %d still people (%d frozen under 2 mm), %d in a camera's view (%d frozen); median bone path %s m"
          % (folder, rep["clip_frames"], rep["still"], rep["frozen"], rep["still_in_a_camera"], rep["frozen_in_a_camera"], rep["median_path_m"]))
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", default="witcher3-novigrad-docks-001")
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--radius", type=float, default=30.0)
    ap.add_argument("--phases", default="s,spin3_90,run")
    ap.add_argument("--blocks", type=int, default=12)
    ap.add_argument("--per-block", type=int, default=5)
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--set", action="append", default=[], help="adapter setting key=json")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    ap.add_argument("--take", default=None, help="read a replay's bones.jsonl instead (probes/replay_probe.py --bones)")
    a = ap.parse_args()
    if a.take:
        rep = from_take(a.take)
        with open(os.path.join(a.take, "bones_report.json"), "w") as f:
            json.dump(rep, f, indent=1)
        return
    settings = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        settings[k] = json.loads(v)
    out = os.path.join(capture_paths.OUT, "probes", "witcher3", "bones", a.tag)
    os.makedirs(out, exist_ok=True)
    ad = adapters_registry.get("witcher3")(settings)
    ad.ensure_ready(restart=False)
    ad.open()
    loc = locs.get(os.path.join(capture_paths.OUT, "locations", "locations.json"), a.location)
    centre = np.asarray(loc["position"], float)
    ad.enter_place(loc.get("place"))
    ad.go_to(loc["position"], loc.get("facing_deg", 0.0))
    ad.set_clock(a.clock)
    ad.hide_subject(True)
    h = math.radians(loc.get("facing_deg", 0.0))
    fwd = np.array([-math.sin(h), math.cos(h), 0.0])
    first = {"pos": list(centre + [0, 0, 1.7]), "fwd": list(fwd), "up": [0.0, 0.0, 1.0], "vfov_deg": 55.0}
    ad.prepare_take({"steps": [{"shots": [first]}]})
    ad.begin_frozen(first)
    for _ in range(int(getattr(ad, "preroll_steps", 0))):
        ad.advance(1.0 / a.fps)
    pose = (first["pos"], first["fwd"], first["up"], first["vfov_deg"])
    report = {"location": a.location, "step_pose": first, "phases": []}
    targets = []      # still people out of the step view, nearest first (after the first phase)
    for ph in a.phases.split(","):
        look = None
        if ph.startswith("look"):
            # steps with the camera at the step pose's position facing one of them all the time
            q = np.asarray(targets[int(ph[4:])], float)
            f = q - np.asarray(first["pos"], float)
            f /= np.linalg.norm(f)
            look = {"pos": first["pos"], "fwd": list(f), "up": [0.0, 0.0, 1.0], "vfov_deg": 55.0}
            ad._step_pose = (np.asarray(first["pos"], float), look["fwd"], look["up"], 55.0)
        if ph.startswith("spin"):
            n, f = ph[4:].split("_")
            ad.settings["step_spin"] = [int(n), float(f)]
        else:
            ad.settings["step_spin"] = None      # the take's steps before step_spin (2026-12-04)
        ad.set_camera(first)
        start = bones(ad, centre, a.radius)
        track = [start]
        t0 = ad.instant()
        for _ in range(a.blocks):
            if ph == "run":
                ad.sess.cmd("pause", 0)
                time.sleep(a.per_block / a.fps)
                ad.sess.cmd("pause", 1)
            else:
                for _ in range(a.per_block):
                    ad.advance(1.0 / a.fps)
            track.append(match(start, bones(ad, centre, a.radius)))
        if look:
            ad.prepare_take({"steps": [{"shots": [first]}]})
        game_s = ad.instant() - t0
        people = []
        for i, p in enumerate(start):
            seq = [t[i] for t in track]
            if any(q is None for q in seq):
                continue
            moved = float(np.linalg.norm(seq[-1]["pos"] - p["pos"]))
            if moved >= 0.02:
                continue
            path = sum(max(float(np.linalg.norm(b[k] - c[k])) for k in ("head", "lhand", "rhand"))
                       for c, b in zip(seq, seq[1:]))
            people.append({"head": [round(float(v), 3) for v in p["head"]],
                           "pos": [round(float(v), 3) for v in p["pos"]], "path_m": round(path, 4),
                           "in_step_view": in_view(pose, p["head"]),
                           "dist_m": round(float(np.linalg.norm((p["pos"] - centre)[:2])), 1)})
        seen = [q["path_m"] for q in people if q["in_step_view"]]
        unseen = [q["path_m"] for q in people if not q["in_step_view"]]
        frozen = lambda xs: sum(1 for x in xs if x < 0.002)
        row = {"phase": ph, "game_s": round(game_s, 3), "people": people,
               "seen": {"n": len(seen), "median_path_m": round(float(np.median(seen)), 4) if seen else None, "frozen": frozen(seen)},
               "unseen": {"n": len(unseen), "median_path_m": round(float(np.median(unseen)), 4) if unseen else None, "frozen": frozen(unseen)}}
        report["phases"].append(row)
        if not targets:
            targets = [q["head"] for q in sorted(people, key=lambda q: q["dist_m"]) if not q["in_step_view"]][:6]
        if targets:
            # the targets' own paths in this phase
            tp = []
            for t in targets:
                m = [q for q in people if np.linalg.norm(np.asarray(q["head"]) - t) < 0.5]
                tp.append(m[0]["path_m"] if m else None)
            row["targets_path_m"] = tp
            print("   targets' bone paths:", tp, flush=True)
        print("%-10s %.2f s: still people in the step view %d (median bone path %s m, %d frozen under 2 mm), out of it %d (median %s m, %d frozen)"
              % (ph, game_s, row["seen"]["n"], row["seen"]["median_path_m"], row["seen"]["frozen"],
                 row["unseen"]["n"], row["unseen"]["median_path_m"], row["unseen"]["frozen"]), flush=True)
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(report, f, indent=1)
    ad.end_frozen()
    ad.hide_subject(False)
    print("saved", out)


if __name__ == "__main__":
    main()
