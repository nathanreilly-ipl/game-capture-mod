"""Whether the people of a take who do not walk still move their bodies: an idle animation (breathing,
shifting weight, turning the head, gestures) or a frozen mannequin. Game-agnostic (it lives here so that a W3 fix merges on its own; it can move to tools/): reads a take's
npc_tracks.jsonl, shots.json, capture_log.jsonl and frames. QC round 7 of The Witcher 3 asked for it
(witcher3-040: 22 of 37 tracks with a path of 0.0 m, "I did not check whether those bodies animate").

    uv run --project . python -m adapters.witcher3.probes.take_pose_change <take folder> [--cameras near_temporal_00,near_temporal_16]
        [--out DIR] [--crops N]

For each track (linked as tools/npc_tracks.py links them) and each fixed camera (a camera whose pose
does not change over the clip; a moving camera's change is parallax), the person's box projected into
every clip frame's picture (the bounding rectangle of its corners), and in it:

- step: the mean absolute difference (levels of 255, grey) of the rectangle between neighbouring clip
  frames, the median over the clip;
- span: the largest difference of the rectangle between clip frame 1 (where the person is first seen)
  and any later clip frame;

and the same two numbers outside every box (the floor: the renderer's own noise between clip frames
in a world that steps, with wind in foliage; JPEG frames add their own). Clip frames where a nearer
person's rectangle covers more than a fifth of the rectangle are skipped (someone walking past is not
the person moving). A still person (path under 0.05 m) whose span is under 1.5 times the floor's is
listed as frozen: a body that did not change while the world ran around it.

It does not know walls: a person behind a beam or a crate (only the boxes of people are known) reads
as frozen. Look at the crops before calling a body frozen (Novigrad Docks, round 7: of the 6 still
people in camera 16, n:30 stands behind beams, n:34 behind a guard; the 16 others are out of every view).

--crops N saves, for the N most and the N least changing still people, a strip of their rectangle at
the first, middle and last clip frame, and the difference map between first and last (x4), into
<out>/npc_pose_change/.

Writes <out>/npc_pose_change.json and prints a table. <out> is <take>/metrics if it exists, else the take.
"""
import argparse
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "tools"))
from npc_tracks import link, load   # noqa: E402
from take_frames import frame_file   # noqa: E402

STILL_M = 0.05          # a track whose whole path is under this is still
FROZEN_RATIO = 1.5      # a still person changing under this many times the floor's span: frozen
COVER = 0.2             # a nearer person's box covering more than this share: the frame is skipped
MIN_PX = 400            # rectangles smaller than this many pixels are not measured


def _shots(take):
    with open(os.path.join(take, "shots.json"), encoding="utf-8") as f:
        shots = json.load(f)
    files = {}
    with open(os.path.join(take, "capture_log.jsonl"), encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r.get("accepted"):
                files[r["id"]] = r["file"]
    per = {}     # camera -> {frame: (shot, file)}
    for st in shots["steps"]:
        for sh in st["shots"]:
            cam = sh["name"].split("_", 1)[1].rsplit("_", 1)[0]
            if sh["id"] in files:
                per.setdefault(cam, {})[st["frame"]] = (sh, files[sh["id"]])
    return per


def _fixed(per):
    out = []
    for cam, fr in per.items():
        poses = {tuple(np.round(np.asarray(s["pos"], float), 4)) + tuple(np.round(np.asarray(s["fwd"], float), 5))
                 for s, _ in fr.values()}
        if len(fr) > 1 and len(poses) == 1:
            out.append(cam)
    return sorted(out)


def _rect(sh, W, H, th):
    pos = np.asarray(sh["pos"], float)
    R, U, F = (np.asarray(sh[k], float) for k in ("right", "up", "fwd"))
    foc = (H / 2) / math.tan(math.radians(float(sh["vfov_deg"]) / 2))
    ax = np.asarray(th.get("axes") or np.eye(3), float)
    hf = np.asarray(th.get("half") or [0.3, 0.3, 0.9], float)
    c = np.asarray(th["center"], float)
    xs, ys = [], []
    for a in (-1, 1):
        for b in (-1, 1):
            for e in (-1, 1):
                q = c + a * hf[0] * ax[0] + b * hf[1] * ax[1] + e * hf[2] * ax[2]
                v = q - pos
                z = float(v @ F)
                if z < 0.05:
                    return None
                xs.append(W / 2 + float(v @ R) / z * foc)
                ys.append(H / 2 - float(v @ U) / z * foc)
    x0, x1 = max(0, int(min(xs))), min(W, int(math.ceil(max(xs))))
    y0, y1 = max(0, int(min(ys))), min(H, int(math.ceil(max(ys))))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    return (x0, y0, x1, y1), float(np.linalg.norm(c - pos))


def _grey(take, f, cache):
    if f not in cache:
        from PIL import Image
        p = frame_file(take, f)
        cache[f] = None if not p else np.asarray(Image.open(p).convert("L"), np.float32)
    return cache[f]


def analyse(take, cameras=None, crops=0, out=None):
    rows, _ = load(take)
    tracks = link(rows)
    per = _shots(take)
    cams = cameras or _fixed(per)
    names = {}
    for key, pts in tracks.items():
        for fr, th in pts:
            names[(fr, tuple(round(float(v), 3) for v in th["center"]))] = "%s:%s" % key
    by_frame = {r["frame"]: r["things"] for r in rows}
    path = {}
    for key, pts in tracks.items():
        c = [np.asarray(th["center"], float) for _, th in pts]
        path["%s:%s" % key] = float(sum(np.linalg.norm(c[i + 1] - c[i]) for i in range(len(c) - 1)))
    report = {"take": take, "cameras": {}, "still_m": STILL_M, "frozen_ratio": FROZEN_RATIO}
    for cam in cams:
        frames = sorted(per.get(cam, {}))
        if not frames:
            continue
        cache = {}
        g0 = _grey(take, per[cam][frames[0]][1], cache)
        H, W = g0.shape
        rects = {}      # name -> {frame: (rect, dist)}
        mask = np.zeros((H, W), bool)
        for fr in frames:
            sh = per[cam][fr][0]
            for th in by_frame.get(fr, []):
                r = _rect(sh, W, H, th)
                if r is None:
                    continue
                (x0, y0, x1, y1), d = r
                mask[y0:y1, x0:x1] = True
                n = names.get((fr, tuple(round(float(v), 3) for v in th["center"])))
                if n:
                    rects.setdefault(n, {})[fr] = r
        # the floor: outside every box ever drawn
        fl_step, fl_span = [], []
        for a, b in zip(frames, frames[1:]):
            d = np.abs(_grey(take, per[cam][b][1], cache) - _grey(take, per[cam][a][1], cache))
            fl_step.append(float(d[~mask].mean()))
            fl_span.append(float(np.abs(_grey(take, per[cam][b][1], cache) - g0)[~mask].mean()))
        floor = {"step": round(float(np.median(fl_step)), 3) if fl_step else None,
                 "span": round(max(fl_span), 3) if fl_span else None, "pixels": int((~mask).sum())}
        people = []
        for n, rf in rects.items():
            def ok(fr):
                (x0, y0, x1, y1), d = rf[fr]
                area = (x1 - x0) * (y1 - y0)
                if area < MIN_PX:
                    return False
                for m, of in rects.items():
                    if m == n or fr not in of or of[fr][1] >= d:
                        continue
                    (a0, b0, a1, b1), _ = of[fr]
                    ix = max(0, min(x1, a1) - max(x0, a0)) * max(0, min(y1, b1) - max(y0, b0))
                    if ix > COVER * area:
                        return False
                return True
            fs = [fr for fr in sorted(rf) if ok(fr)]
            if len(fs) < 2:
                continue
            still = path.get(n, 0.0) < STILL_M
            steps, span, first = [], 0.0, fs[0]
            # a still person's rectangle stays put: compare the same rectangle (the first frame's)
            r0 = rf[first][0]
            for a, b in zip(fs, fs[1:]):
                x0, y0, x1, y1 = rf[b][0] if not still else r0
                ga, gb = _grey(take, per[cam][a][1], cache), _grey(take, per[cam][b][1], cache)
                if b == a + 1:
                    steps.append(float(np.abs(gb[y0:y1, x0:x1] - ga[y0:y1, x0:x1]).mean()))
                x0, y0, x1, y1 = r0 if still else rf[b][0]
                gf = _grey(take, per[cam][first][1], cache)
                if still:
                    span = max(span, float(np.abs(gb[y0:y1, x0:x1] - gf[y0:y1, x0:x1]).mean()))
            x0, y0, x1, y1 = r0
            p = {"track": n, "path_m": round(path.get(n, 0.0), 3), "still": still,
                 "distance_m": round(rf[first][1], 1), "rect": [x0, y0, x1, y1], "frames": len(fs),
                 "step": round(float(np.median(steps)), 3) if steps else None}
            if still:
                p["span"] = round(span, 3)
                p["span_ratio"] = round(span / floor["span"], 2) if floor["span"] else None
                p["frozen"] = bool(floor["span"] and span < FROZEN_RATIO * floor["span"])
                p["first"], p["last"] = fs[0], fs[-1]
            people.append(p)
        people.sort(key=lambda p: (not p["still"], -(p.get("span_ratio") or 0)))
        report["cameras"][cam] = {"floor": floor, "people": people,
                                  "still": sum(p["still"] for p in people),
                                  "frozen": [p["track"] for p in people if p.get("frozen")]}
        if crops and out:
            _crops(take, per[cam], cam, [p for p in people if p["still"]], crops, os.path.join(out, "npc_pose_change"), cache)
    return report


def _crops(take, frames, cam, still, n, d, cache):
    from PIL import Image
    os.makedirs(d, exist_ok=True)
    pick = still[:n] + [p for p in still[-n:] if p not in still[:n]]
    for p in pick:
        x0, y0, x1, y1 = p["rect"]
        a, b = p["first"], p["last"]
        mid = sorted(f for f in frames if a <= f <= b)[len([f for f in frames if a <= f <= b]) // 2]
        tiles = [_grey(take, frames[f][1], cache)[y0:y1, x0:x1] for f in (a, mid, b)]
        diff = np.clip(np.abs(tiles[2] - tiles[0]) * 4, 0, 255)
        strip = np.concatenate(tiles + [diff], axis=1).astype(np.uint8)
        im = Image.fromarray(strip)
        s = max(1, int(240 / max(1, y1 - y0)))
        im = im.resize((im.width * s, im.height * s), Image.NEAREST)
        im.save(os.path.join(d, "%s_%s_ratio%.1f.png" % (cam, p["track"].replace(":", ""), p.get("span_ratio") or 0)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("take")
    ap.add_argument("--cameras", default=None, help="comma-separated; default: every camera whose pose is fixed")
    ap.add_argument("--out", default=None)
    ap.add_argument("--crops", type=int, default=0)
    a = ap.parse_args(argv)
    out = a.out or (os.path.join(a.take, "metrics") if os.path.isdir(os.path.join(a.take, "metrics")) else a.take)
    os.makedirs(out, exist_ok=True)
    rep = analyse(a.take, a.cameras.split(",") if a.cameras else None, a.crops, out)
    with open(os.path.join(out, "npc_pose_change.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    for cam, c in rep["cameras"].items():
        print("%s: floor step %s span %s (outside every box, %d px); %d still people, frozen: %s"
              % (cam, c["floor"]["step"], c["floor"]["span"], c["floor"]["pixels"], c["still"], c["frozen"] or "none"))
        for p in c["people"]:
            print("  %-6s path %6.2f m  %5.1f m away  %3d frames  step %6s  %s" % (
                p["track"], p["path_m"], p["distance_m"], p["frames"], p["step"],
                ("span %.2f (x%.2f floor)%s" % (p["span"], p["span_ratio"] or 0, "  FROZEN" if p["frozen"] else ""))
                if p["still"] else "walking"))
    print("wrote", os.path.join(out, "npc_pose_change.json"))


if __name__ == "__main__":
    main()
