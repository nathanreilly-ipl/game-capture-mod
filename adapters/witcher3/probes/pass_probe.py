"""Walkers passing each other: does the way a take steps the world let them pass through each other
more than the game does in play? (witcher3-047/049)

A take steps the world 1/30 s at a time over 32 frames (step_frames), so each frame of the game covers
about 1 ms of game time, against 13-30 ms in play. If the game's steering (people giving way to each
other) worked on frames or on real time, tiny frames could make walkers brush through each other more.
The probe runs the world in steps of --step seconds as the adapter makes them (step pose, the camera
turning round in each), in alternating segments of two kinds that differ only in frames per step:
  take: --step s over --step * fps * step_frames frames (about 1 ms of game time a frame, as a take)
  play: --step s over --step / the real frame time frames (a frame's game time as in play)
After each step the people within --radius of the rig's centre are read by handle (cm_watch at the
start of each segment, cm_watched after each step). Between two samples each person is taken to move
in a straight line; for every pair of people on one level (|dz| < 1 m) of whom at least one walks, an
encounter is a stretch where they come within --near m, and its closest centre distance is computed on
those lines.

    uv run --project . python -m adapters.witcher3.probes.pass_probe --shots <take>/shots.json
        [--segments 6] [--segment-s 20] [--step 0.25] [--radius 45] [--tag name]

Writes out/probes/witcher3/pass/<tag>.json (written again after every segment) and prints, per kind:
walker-seconds watched, encounters (closest under --near), closest centres under 0.5 m and 0.35 m.
"""
import argparse
import json
import math
import os
import time

from capture import adapters_registry, paths as capture_paths
from capture import locations as locs

WALK_M_S = 0.4


def seg_closest(a0, a1, b0, b1):
    """Closest distance (xy) between two points moving in straight lines over one interval, and when (0-1)."""
    px, py = a0[0] - b0[0], a0[1] - b0[1]
    vx, vy = (a1[0] - a0[0]) - (b1[0] - b0[0]), (a1[1] - a0[1]) - (b1[1] - b0[1])
    vv = vx * vx + vy * vy
    t = 0.0 if vv < 1e-12 else max(0.0, min(1.0, -(px * vx + py * vy) / vv))
    return math.hypot(px + vx * t, py + vy * t), t


def encounters(tracks, dt, near):
    """tracks: {key: [q or None per sample]}, q = [x, y, z, heading]. Encounters closer than `near`, and
    the walker-seconds watched (seconds of people moving at WALK_M_S or more)."""
    keys = sorted(tracks)
    n = max(len(v) for v in tracks.values())
    for k in keys:
        tracks[k] = tracks[k] + [None] * (n - len(tracks[k]))
    speed = {k: [math.hypot(b[0] - a[0], b[1] - a[1]) / dt if a and b else None
                 for a, b in zip(tracks[k], tracks[k][1:])] for k in keys}
    walker_s = sum(dt for k in keys for s in speed[k] if s is not None and s >= WALK_M_S)
    out = []
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            cur = None
            for j in range(n - 1):
                pa0, pa1, pb0, pb1 = tracks[a][j], tracks[a][j + 1], tracks[b][j], tracks[b][j + 1]
                d = None
                if pa0 and pa1 and pb0 and pb1 and abs(pa0[2] - pb0[2]) < 1.0:
                    va, vb = speed[a][j] or 0.0, speed[b][j] or 0.0
                    if max(va, vb) >= WALK_M_S:
                        d, t = seg_closest(pa0, pa1, pb0, pb1)
                if d is not None and d < near:
                    sp = [round(speed[a][j] or 0, 2), round(speed[b][j] or 0, 2)]
                    if cur is None:
                        cur = {"people": [a, b], "from": j, "to": j + 1, "closest_m": d, "at": j + t, "speeds": sp}
                    else:
                        cur["to"] = j + 1
                        if d < cur["closest_m"]:
                            cur.update(closest_m=d, at=j + t, speeds=sp)
                elif cur is not None:
                    out.append(cur)
                    cur = None
            if cur is not None:
                out.append(cur)
    for e in out:
        e["closest_m"] = round(e["closest_m"], 3)
        e["at"] = round(e["at"], 2)
    return out, walker_s


def summary(encs, walker_s):
    u5 = sum(e["closest_m"] < 0.5 for e in encs)
    return {"walker_s": round(walker_s, 1), "encounters": len(encs), "under_0.5": u5,
            "under_0.35": sum(e["closest_m"] < 0.35 for e in encs),
            "under_0.5_per_walker_min": round(u5 / max(walker_s / 60, 1e-9), 3),
            "closest": sorted(e["closest_m"] for e in encs)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", required=True)
    ap.add_argument("--location", default="witcher3-novigrad-docks-001")
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--segments", type=int, default=6, help="segments, alternating take, play, take, ...")
    ap.add_argument("--first", default="take", choices=["take", "play"])
    ap.add_argument("--segment-s", type=float, default=20.0)
    ap.add_argument("--step", type=float, default=0.25)
    ap.add_argument("--radius", type=float, default=45.0)
    ap.add_argument("--near", type=float, default=1.0)
    ap.add_argument("--no-goto", action="store_true")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    a = ap.parse_args()
    shots = json.load(open(a.shots))
    fps = float(shots.get("fps") or 30)
    first = shots["steps"][0]["shots"][0]
    allp = [s["pos"] for st in shots["steps"] for s in st["shots"]]
    centre = [sum(p[i] for p in allp) / len(allp) for i in range(3)]
    ad = adapters_registry.get("witcher3")(None)
    ad.ensure_ready(restart=False)
    ad.open()
    loc = locs.get(os.path.join(capture_paths.OUT, "locations", "locations.json"), a.location)
    if not a.no_goto:
        ad.enter_place(loc.get("place"))
        ad.go_to(loc["position"], loc.get("facing_deg", 0.0))
        ad.set_clock(a.clock)
    ad.prepare_take(shots)
    take_frames = max(1, round(a.step * fps * int(ad.settings["step_frames"])))
    out = os.path.join(capture_paths.OUT, "probes", "witcher3", "pass")
    os.makedirs(out, exist_ok=True)
    rep = {"tag": a.tag, "location": a.location, "step": a.step, "near": a.near, "centre": centre,
           "segments": [], "by_kind": {}}

    def write():
        for kind in ("take", "play"):
            encs = [e for s in rep["segments"] if s["kind"] == kind for e in s["encounters"]]
            ws = sum(s["walker_s"] for s in rep["segments"] if s["kind"] == kind)
            rep["by_kind"][kind] = summary(encs, ws)
        with open(os.path.join(out, a.tag + ".json"), "w") as f:
            json.dump(rep, f)

    t0 = time.time()
    try:
        ad.hide_subject(True)
        ad.begin_frozen(first)
        rep["player"] = [float(v) for v in ad.sess.state()["player"].split(",")]
        kinds = ["take", "play"] if a.first == "take" else ["play", "take"]
        for si in range(a.segments):
            kind = kinds[si % 2]
            ad.settings["step_frames"] = 32
            ad.advance(1.0 / fps)          # measures the real frame time (ad._frame_s)
            play_frames = max(1, round(a.step / max(ad._frame_s or 1 / 60, 0.004)))
            ad.settings["step_frames"] = take_frames if kind == "take" else play_frames
            ad.sess.cmd("watch", centre[0], centre[1], centre[2], a.radius, timeout=20)
            tracks = {}

            def read(i):
                for line in ad.sess.cmd("watched", timeout=20).data:
                    k, rest = line.split(" ", 1)
                    parts = rest.split()
                    q = None if rest == "gone" else [float(v) for v in parts[0].split(",")] + [float(parts[1])]
                    tracks.setdefault(k, [None] * i)
                    tracks[k].append(q)

            read(0)
            got_s = []
            for i in range(int(round(a.segment_s / a.step))):
                got_s.append(ad.advance(a.step)["advanced_s"])
                read(i + 1)
            encs, walker_s = encounters(tracks, a.step, a.near)
            seg = {"kind": kind, "frames_per_step": ad.settings["step_frames"],
                   "frame_game_ms": round(1000 * a.step / ad.settings["step_frames"], 2),
                   "real_frame_ms": round(1000 * (ad._frame_s or 0), 2), "people": len(tracks),
                   "step_s": [round(min(got_s), 4), round(max(got_s), 4)], "wall_s": round(time.time() - t0, 1),
                   "encounters": encs, "walker_s": walker_s, "tracks": tracks}
            rep["segments"].append(seg)
            write()
            print(si, kind, "frames/step", seg["frames_per_step"], "game ms/frame", seg["frame_game_ms"],
                  "people", seg["people"], json.dumps(summary(encs, walker_s)), flush=True)
        ad.settings["step_frames"] = 32
        ad.end_frozen()
    finally:
        try:
            ad.hide_subject(False)
        except Exception as e:  # noqa: BLE001
            print("unhide:", e)
    write()
    print(json.dumps(rep["by_kind"], indent=1))


if __name__ == "__main__":
    main()
