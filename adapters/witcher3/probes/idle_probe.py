"""Do people who stand still move their bodies through a take's time steps (idle animations), or stand
as frozen mannequins?

    uv run --project . python -m adapters.witcher3.probes.idle_probe [--location witcher3-novigrad-docks-001]
        [--people 5] [--blocks 12] [--per-block 5] [--dist 2.6] [--tag name]

QC round 7, witcher3-040: at Novigrad Docks 22 of 37 tracked people had a path of exactly 0.0 m over
the 30 clip frames, and the reviewer could not tell from the take whether their bodies animate (most
stand behind the rig, out of every camera; the few in view are 15-40 m away and behind others).

The probe sets up a take as capture/runner.py does (place, clock, the subject hidden as a ghost at
the rig, the world held, the adapter's pre-roll), lists the people within --radius, steps the world
10 times and keeps the people who did not move (under 2 cm): the still ones. For up to --people of
them (nearest the rig first) it puts a camera --dist metres from the person, on the side towards the
rig, at head height, looking at the chest, and captures it:

- twice in the held world (no step between): the floor, the renderer's own noise;
- then, per phase of --phases, --blocks times after --per-block steps of 1/30 s each spread over the
  phase's frames (s32: as a take; s4: 8 ms frames), or the world let run freely (run), every person again;

For each person, the mean absolute difference (levels of 255, grey) inside the person's projected box
against the first capture, and the same in the picture outside the box (the background, which only
the renderer's noise and wind change), per block. A body that animates changes inside its box far
above the background; a frozen one does not. Saves the captures and a sheet per person (first,
middle, last, the difference first->last x4) under out/probes/witcher3/idle/<tag>/.
"""
import argparse
import json
import math
import os
import time

import numpy as np
from PIL import Image

from capture import adapters_registry, paths as capture_paths
from capture import locations as locs


def grey(p):
    return np.asarray(Image.open(p).convert("L"), dtype=np.float32)


def look_at(pos, target, vfov):
    f = np.asarray(target, float) - np.asarray(pos, float)
    f /= np.linalg.norm(f)
    r = np.cross(f, [0.0, 0.0, 1.0])
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    return {"pos": list(map(float, pos)), "fwd": list(map(float, f)), "right": list(map(float, r)),
            "up": list(map(float, u)), "vfov_deg": float(vfov)}


def box_rect(shot, th, W, H):
    pos = np.asarray(shot["pos"]); R, U, F = (np.asarray(shot[k]) for k in ("right", "up", "fwd"))
    foc = (H / 2) / math.tan(math.radians(shot["vfov_deg"] / 2))
    ax = np.asarray(th["axes"], float); hf = np.asarray(th["half"], float); c = np.asarray(th["center"], float)
    xs, ys = [], []
    for a in (-1, 1):
        for b in (-1, 1):
            for e in (-1, 1):
                v = c + a * hf[0] * ax[0] + b * hf[1] * ax[1] + e * hf[2] * ax[2] - pos
                z = float(v @ F)
                xs.append(W / 2 + float(v @ R) / z * foc)
                ys.append(H / 2 - float(v @ U) / z * foc)
    return (max(0, int(min(xs))), max(0, int(min(ys))), min(W, int(max(xs))), min(H, int(max(ys))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", default="witcher3-novigrad-docks-001")
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--radius", type=float, default=40.0)
    ap.add_argument("--people", type=int, default=5)
    ap.add_argument("--blocks", type=int, default=12)
    ap.add_argument("--per-block", type=int, default=5)
    ap.add_argument("--dist", type=float, default=2.2)
    ap.add_argument("--phases", default="s32",
                    help="comma-separated, each --blocks blocks: s<n> = --per-block steps of 1/fps spread over n frames "
                         "each, x<k> = steps of k/fps each (--per-block/k of them), t<d> = steps of 1/fps with every person's animation tick distances (budgeted, disabled) set to d m, a<n> = steps of 1/fps with the game's ForceActorLOD(true, n), v<i> = steps of 1/fps with the camera at person i's camera through them, run = the world let run freely (our pause off) for --per-block/fps real seconds")
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--set", action="append", default=[], help="adapter setting key=json")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    a = ap.parse_args()
    settings = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        settings[k] = json.loads(v)
    out = os.path.join(capture_paths.OUT, "probes", "witcher3", "idle", a.tag)
    os.makedirs(out, exist_ok=True)
    settings.setdefault("step_spin", None)     # its phases are the steps before step_spin (2026-12-04)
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
    first = look_at(centre + [0, 0, 1.7], centre + [-math.sin(h) * 5, math.cos(h) * 5, 1.2], 55.0)
    ad.prepare_take({"steps": [{"shots": [first]}]})
    ad.begin_frozen(first)
    for _ in range(int(getattr(ad, "preroll_steps", 0))):
        ad.advance(1.0 / a.fps)
    t0 = ad.obstacles(list(centre), a.radius)
    for _ in range(10):
        ad.advance(1.0 / a.fps)
    t1 = ad.obstacles(list(centre), a.radius)
    still = []
    for th in t0:
        if th["kind"] != "human":
            continue
        c = np.asarray(th["center"])
        d = min((float(np.linalg.norm(np.asarray(o["center"]) - c)) for o in t1), default=9)
        if d < 0.02:
            others = min((float(np.linalg.norm((np.asarray(o["center"]) - c)[:2])) for o in t0 if o is not th), default=9)
            still.append((float(np.linalg.norm((c - centre)[:2])), others, th))
    moving = sum(1 for th in t0 if th["kind"] == "human") - len(still)
    print("people within %.0f m: %d, still over 10 steps: %d, moving: %d" % (a.radius, len(t0), len(still), moving))
    # the nearest still people that stand at least 1 m from anyone else (a clean view of one body)
    still.sort(key=lambda s: s[0])
    pick = [s for s in still if s[1] > 1.0][:a.people] or still[:a.people]
    cams = []
    for dist, _, th in pick:
        c = np.asarray(th["center"], float)
        to = centre[:2] - c[:2]
        to = to / (np.linalg.norm(to) or 1)
        pos = np.array([c[0] + to[0] * a.dist, c[1] + to[1] * a.dist, c[2] + th["half"][2] * 0.45])
        cams.append((th, look_at(pos, c, 50.0), dist))
    rows = {i: [] for i in range(len(cams))}

    def shoot(tag):
        for i, (th, sh, _) in enumerate(cams):
            ad.set_camera(sh)
            p = os.path.join(out, "p%d_%s.bmp" % (i, tag))
            ad.capture(p, None)
            rows[i].append((tag, p))

    shoot("held0")
    shoot("held1")
    phases = []
    keep_pose = ad._step_pose
    for n_ph, ph in enumerate(a.phases.split(",")):
        name = ph if a.phases.split(",").index(ph) == n_ph else "%s.%d" % (ph, n_ph)   # a phase again: its own files
        # each phase measured against the last capture before it (its own start)
        start_tag = rows[0][-1][0] if rows and rows[0] else "held1"
        t_start = ad.instant()
        for b in range(1, a.blocks + 1):
            if ph == "run":
                # the world as in play: our pause off for a while, then on again
                ad.sess.cmd("pause", 0)
                time.sleep(a.per_block / a.fps)
                ad.sess.cmd("pause", 1)
            elif ph.startswith("t"):
                # every person's animation tick distances overridden (cm_animtick), then steps as a take
                if b == 1:
                    d = float(ph[1:])
                    r = ad.sess.cmd("animtick", float(centre[0]), float(centre[1]), float(centre[2]), a.radius, 0.0, 0.0, 0)
                    print("animtick before:", r.text, *r.data[:4], sep="\n  ", flush=True)
                    r = ad.sess.cmd("animtick", float(centre[0]), float(centre[1]), float(centre[2]), a.radius, d, d, 1)
                    r = ad.sess.cmd("animtick", float(centre[0]), float(centre[1]), float(centre[2]), a.radius, 0.0, 0.0, 0)
                    print("animtick after:", r.text, *r.data[:2], sep="\n  ", flush=True)
                for _ in range(a.per_block):
                    ad.advance(1.0 / a.fps)
            elif ph.startswith("a"):
                # the game's own console command ForceActorLOD(true, n) (CPPForceActorLOD), typed raw
                # (no answer comes back), then steps of 1/fps as a take takes them
                if b == 1:
                    ad.sess._type(ad.sess.hwnd(), "ForceActorLOD(true, %d)" % int(ph[1:]))
                    ad.sess.state()
                for _ in range(a.per_block):
                    ad.advance(1.0 / a.fps)
                if b == a.blocks:
                    ad.sess._type(ad.sess.hwnd(), "ForceActorLOD(false)")
                    ad.sess.state()
            elif ph.startswith("v"):
                # steps of 1/fps taken with the camera at person i's camera (step_from that pose)
                sh = cams[int(ph[1:])][1]
                ad._step_pose = (np.asarray(sh["pos"], float), sh["fwd"], sh["up"], sh["vfov_deg"])
                for _ in range(a.per_block):
                    ad.advance(1.0 / a.fps)
                ad._step_pose = keep_pose
            elif ph.startswith("x"):
                # longer steps: per_block/k steps of k/fps each (step_frames as set)
                k = int(ph[1:])
                for _ in range(max(1, a.per_block // k)):
                    ad.advance(k / a.fps)
            else:
                ad.settings["step_frames"] = int(ph[1:])
                for _ in range(a.per_block):
                    ad.advance(1.0 / a.fps)
            shoot("%s_%02d" % (name, b))
        phases.append({"phase": name, "from": start_tag, "game_s": round(ad.instant() - t_start, 4)})
        print("phase %s: %.3f s of engine time over %d blocks" % (ph, phases[-1]["game_s"], a.blocks), flush=True)
    after = ad.obstacles(list(centre), a.radius)
    report = {"phases": phases, "location": a.location, "people_within": len(t0), "still": len(still), "moving": moving, "people": []}
    for i, (th, sh, dist) in enumerate(cams):
        g0 = grey(rows[i][0][1])
        H, W = g0.shape
        x0, y0, x1, y1 = box_rect(sh, th, W, H)
        inside = np.zeros_like(g0, bool)
        inside[y0:y1, x0:x1] = True
        c = np.asarray(th["center"])
        moved = min((float(np.linalg.norm(np.asarray(o["center"]) - c)) for o in after), default=None)
        per = []
        files = dict(rows[i])
        for ph in phases:
            gs = grey(files[ph["from"]])
            for tag, p in rows[i]:
                if tag.startswith(ph["phase"] + "_"):
                    d = np.abs(grey(p) - gs)
                    per.append({"at": tag, "body": round(float(d[inside].mean()), 3), "background": round(float(d[~inside].mean()), 3)})
        d = np.abs(grey(files["held1"]) - g0)
        held = {"at": "held1", "body": round(float(d[inside].mean()), 3), "background": round(float(d[~inside].mean()), 3)}
        # which of the probe's cameras see this person (the box's centre inside the frustum): a v<j> phase
        # steps with camera j, so this says whom that phase showed to the game
        seen_by = []
        for j, (_, sj, _) in enumerate(cams):
            v = np.asarray(th["center"], float) - np.asarray(sj["pos"], float)
            z = float(v @ np.asarray(sj["fwd"]))
            if z > 0.05:
                t = math.tan(math.radians(sj["vfov_deg"] / 2))
                if abs(float(v @ np.asarray(sj["up"]))) / z < t and abs(float(v @ np.asarray(sj["right"]))) / z < t * 16 / 9:
                    seen_by.append(j)
        rep = {"center": th["center"], "seen_by_cameras": seen_by, "camera": sh, "person": i, "name": th.get("name"), "from_rig_m": round(dist, 1), "moved_by_end_m": round(moved, 3) if moved is not None else None,
               "box": [x0, y0, x1, y1], "changes": per}
        rep["held"] = held
        report["people"].append(rep)
        print("person %d (%.1f m from the rig, moved %.3f m by the end; box %s; in the view of cameras %s): held body %.2f bg %.2f"
              % (i, dist, rep["moved_by_end_m"] or 0, rep["box"], seen_by, held["body"], held["background"]))
        for ph in phases:
            q = [x for x in per if x["at"].startswith(ph["phase"] + "_")]
            print("   %-4s body %s | bg %s" % (ph["phase"], " ".join("%.2f" % x["body"] for x in q), " ".join("%.2f" % x["background"] for x in q)))
        ims = [Image.open(rows[i][k][1]).convert("RGB") for k in (0, len(rows[i]) // 2, -1)]
        dm = Image.fromarray(np.clip(np.abs(grey(rows[i][-1][1]) - g0) * 4, 0, 255).astype(np.uint8)).convert("RGB")
        tiles = [im.resize((640, 360)) for im in ims + [dm]]
        sheet = Image.new("RGB", (640 * 4, 360))
        for k, t in enumerate(tiles):
            sheet.paste(t, (640 * k, 0))
        sheet.save(os.path.join(out, "person%d_sheet.jpg" % i), quality=88)
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(report, f, indent=1)
    ad.end_frozen()
    ad.hide_subject(False)
    print("saved", out)


if __name__ == "__main__":
    main()
