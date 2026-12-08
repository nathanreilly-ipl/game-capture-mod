"""Listed people drawn in some clip frames of a take and not in others, from the take's own pictures (QC round 18,
cyberpunk-093: a woman 35 m from camera 16 listed all along but drawn only from clip frame 7; too small for
tools/temporal_flicker.py's pops at 480x270). Per fixed camera and per listed person (tools/npc_tracks.py's tracks,
linked by place) whose box is in the picture, its box is cropped in every clip frame (the box follows the person) and
compared with the clip frame before. A walker changes its crop a little per clip frame; one drawn in one clip frame
and not the next (or the reverse) changes it a lot once. A clip frame is flagged when its change is over --ratio times
the track's median and over --floor levels of 255; the sheet shows each flagged track's crops through the clip, so a
passer-by in front (real motion) can be told from a person appearing or vanishing.

    uv run --project . python -m adapters.cyberpunk.probes.track_crops <take dir> [--cameras near_temporal_00,near_temporal_16]
        [--min-m 8] [--ratio 3] [--floor 8] [--out DIR]
"""
import argparse
import json
import math
import os
import sys
from collections import defaultdict

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "tools"))
import npc_tracks  # noqa: E402


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--cameras", default="near_temporal_00,near_temporal_16")
    ap.add_argument("--min-m", type=float, default=8.0)
    ap.add_argument("--ratio", type=float, default=3.0)
    ap.add_argument("--floor", type=float, default=8.0)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    out = a.out or os.path.join(a.take, "track_crops")
    os.makedirs(out, exist_ok=True)
    rows, _ = npc_tracks.load(a.take)
    names = npc_tracks.keys_by_thing(rows)
    by_frame = {r["frame"]: r["things"] for r in rows}
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    files = {}
    for line in open(os.path.join(a.take, "capture_log.jsonl")):
        r = json.loads(line)
        if r.get("accepted"):
            files[r["id"]] = os.path.join(a.take, r["file"])
    report = {}
    for cam in a.cameras.split(","):
        crops = defaultdict(dict)    # track -> frame -> (crop array, box, lens m)
        pics = {}
        for st in shots["steps"]:
            sh = next((s for s in st["shots"] if cam == s["name"].split("_", 1)[1].rsplit("_", 1)[0]), None)
            if sh is None or sh["id"] not in files:
                continue
            im = Image.open(files[sh["id"]]).convert("RGB")
            W, H = im.size
            pics[st["frame"]] = im
            pos = np.asarray(sh["pos"], float)
            R, U, F = (np.asarray(sh[k], float) for k in ("right", "up", "fwd"))
            foc = (H / 2) / math.tan(math.radians(float(sh["vfov_deg"]) / 2))
            for th in by_frame.get(st["frame"], []):
                if th.get("kind") != "human":
                    continue
                c = np.asarray(th["center"], float)
                ax = np.asarray(th.get("axes") or np.eye(3), float)
                hf = np.asarray(th.get("half") or [0.35, 0.35, 0.92], float)
                pts = []
                for sg in [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]:
                    v = c + sum(s * hf[i] * ax[i] for i, s in enumerate(sg)) - pos
                    zf = float(v @ F)
                    if zf < 0.05:
                        break
                    pts.append((W / 2 + float(v @ R) / zf * foc, H / 2 - float(v @ U) / zf * foc))
                if len(pts) < 8:
                    continue
                x0, y0 = int(min(p[0] for p in pts)), int(min(p[1] for p in pts))
                x1, y1 = int(max(p[0] for p in pts)), int(max(p[1] for p in pts))
                if x0 < 0 or y0 < 0 or x1 > W or y1 > H or x1 - x0 < 3 or y1 - y0 < 6:
                    continue
                lens = float(np.linalg.norm(c - pos))
                if lens < a.min_m:
                    continue
                name = names.get((st["frame"], tuple(round(float(v), 3) for v in th["center"])), "?")
                arr = np.asarray(im.crop((x0, y0, x1, y1)).resize((24, 48), Image.BOX), np.float32)
                crops[name][st["frame"]] = (arr, (x0, y0, x1, y1), lens)
        flagged = []
        for name, per in crops.items():
            fs = sorted(per)
            d = {f1: float(np.abs(per[f1][0] - per[f0][0]).mean()) for f0, f1 in zip(fs, fs[1:]) if f1 == f0 + 1}
            if len(d) < 3:
                continue
            med = float(np.median(list(d.values())))
            for f, v in d.items():
                if v > a.floor and v > a.ratio * max(med, 1.0):
                    flagged.append({"track": name, "clip_frame": f, "change": round(v, 2), "median": round(med, 2),
                                    "lens_m": round(per[f][2], 1), "box": per[f][1]})
        flagged.sort(key=lambda x: (x["clip_frame"], -x["change"]))
        n = sum(1 for per in crops.values() if len(per) >= 4)
        print("%s: %d listed people in the picture (4+ clip frames), %d flagged clip frames" % (cam, n, len(flagged)))
        for f in flagged:
            print("   ", json.dumps(f))
        report[cam] = {"people": n, "flagged": flagged}
        tracks = list(dict.fromkeys(f["track"] for f in flagged))
        if tracks:
            frames = sorted(pics)
            S = Image.new("RGB", (56 * len(frames), 100 * len(tracks)))
            for j, t in enumerate(tracks):
                for i, fr in enumerate(frames):
                    if fr in crops[t]:
                        x0, y0, x1, y1 = crops[t][fr][1]
                        pad = int((y1 - y0) * 0.5) + 6
                        S.paste(pics[fr].crop((x0 - pad, y0 - pad, x1 + pad, y1 + pad)).resize((56, 84)), (i * 56, j * 100 + 16))
                    hit = any(f["track"] == t and f["clip_frame"] == fr for f in flagged)
                    ImageDraw.Draw(S).text((i * 56 + 2, j * 100 + 2), "%s %d" % (t, fr), fill=(255, 60, 60) if hit else (255, 255, 0))
            S.save(os.path.join(out, "track_crops_%s.jpg" % cam), quality=88)
    json.dump(report, open(os.path.join(out, "track_crops.json"), "w"), indent=1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
