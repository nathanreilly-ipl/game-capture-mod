"""Whole-frame brightness of a take's fixed cameras over its clip frames, from capture_log.jsonl alone (no
frames read, so it runs in seconds on a 20,000-shot take). Game-agnostic.

Each shot's log line carries the picture's mean luminance (levels of 255). For every fixed camera (3 or more
clip frames, the same rendered pose in all of them) each clip frame is compared with the camera's own median
over the take:

    off_share        share of (camera, clip frame) shots more than --off (default 2%) from their camera's
                     median: an eye that re-adapts through a clip frame's many views darkens or brightens
                     some cameras and not others, which the median over cameras hides (GTA V's pool,
                     2026-12-06: the Venice arcade walk's median over its 126 cameras stayed within 1% while
                     44 cameras dipped 2-6% after each sweep)
    worst            the largest |shot / camera median - 1|, with its camera and clip frame
    frames_most_off  the clip frames where the most cameras are off (where to look)
    by_frame         the median over cameras of luminance(clip frame) / luminance(clip frame 1)
    blips            single shots at least --blip levels (default 2) from the mean of the same camera's
                     neighbouring clip frames while those two agree within half of it: a one-shot exposure
                     blip that comes back

The luminance is the whole frame's: a walker or car filling part of one view moves it too. Before calling a
camera's flag exposure, look at the frames or compare regions (tools/region_series.py, temporal_flicker.py's
exposure_by_frame over the pixels that hardly change).

    uv run --project . python tools/camera_brightness.py <take> [<take> ...] [--off 0.02] [--blip 2] [--json]
"""
import argparse
import json
import os
import statistics
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from take_frames import logged  # noqa: E402

POSE_M, POSE_DEG = 0.01, 0.05   # a camera whose rendered pose moves more than this between clip frames is not fixed


def _floats(text):
    try:
        return [float(v) for v in str(text).split()]
    except ValueError:
        return None


def fixed_cameras(take):
    """{camera: {clip frame: luminance}} for the fixed cameras of a take. The clip frame comes from the shot's
    name (t<frame>_<camera>_<index>), as in temporal_flicker.py. A camera whose log lines carry no rendered
    pose is kept (it cannot be told from a moving one; the output says how many)."""
    lum, poses = defaultdict(dict), defaultdict(list)
    for e in logged(take):
        if not e.get("accepted", True) or not (e.get("picture") or {}).get("luminance"):
            continue
        head, rest = e["name"].split("_", 1)
        cam = rest.rsplit("_", 1)[0]
        frame = int(head[1:])
        lum[cam][frame] = float(e["picture"]["luminance"])
        pos, rot = _floats(e.get("rendered_pos")), _floats(e.get("rendered_rot"))
        if pos and rot:
            poses[cam].append((pos, rot))
    out, unposed = {}, 0
    for cam, d in lum.items():
        if len(d) < 3:
            continue
        p = poses.get(cam)
        if p:
            p0, r0 = p[0]
            if any(max(abs(a - b) for a, b in zip(pos, p0)) > POSE_M
                   or max(min(abs(a - b) % 360, 360 - abs(a - b) % 360) for a, b in zip(rot, r0)) > POSE_DEG
                   for pos, rot in p):
                continue
        else:
            unposed += 1
        out[cam] = d
    return out, unposed


def measure(take, off=0.02, blip=2.0):
    cams, unposed = fixed_cameras(take)
    r = {"take": take, "cameras": len(cams), "cameras_without_pose": unposed}
    if not cams:
        return r
    n = n_off = 0
    worst = (0.0, None, None)
    per_frame = defaultdict(int)
    for cam, d in cams.items():
        m = statistics.median(d.values())
        for f, v in d.items():
            dev = v / m - 1 if m else 0.0
            n += 1
            if abs(dev) > abs(worst[0]):
                worst = (dev, cam, f)
            if abs(dev) > off:
                n_off += 1
                per_frame[f] += 1
    frames = sorted({f for d in cams.values() for f in d})
    by_frame = {}
    for f in frames:
        ratios = [d[f] / d[frames[0]] for d in cams.values() if f in d and frames[0] in d and d[frames[0]]]
        if ratios:
            by_frame[f] = round(statistics.median(ratios), 4)
    blips = []
    for cam, d in cams.items():
        for f, v in d.items():
            a, b = d.get(f - 1), d.get(f + 1)
            if a is None or b is None:
                continue
            ref = (a + b) / 2
            if abs(v - ref) >= blip and abs(a - b) < blip / 2:
                blips.append({"frame": f, "camera": cam, "levels": round(v - ref, 2)})
    blips.sort(key=lambda x: (x["frame"], x["camera"]))
    r.update({
        "shots": n, "off_threshold": off, "off_share": round(n_off / n, 4),
        "worst": {"ratio": round(worst[0], 4), "camera": worst[1], "frame": worst[2]},
        "frames_most_off": [{"frame": f, "cameras": c}
                            for f, c in sorted(per_frame.items(), key=lambda x: -x[1])[:8]],
        "by_frame_min": min(by_frame.items(), key=lambda x: x[1]) if by_frame else None,
        "by_frame_max": max(by_frame.items(), key=lambda x: x[1]) if by_frame else None,
        "by_frame": by_frame, "blip_threshold": blip, "blips": blips,
    })
    return r


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("takes", nargs="+")
    ap.add_argument("--off", type=float, default=0.02, help="a shot is off when this far from its camera's median")
    ap.add_argument("--blip", type=float, default=2.0, help="levels of 255 for a one-shot blip")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    results = [measure(t, a.off, a.blip) for t in a.takes]
    if a.json:
        print(json.dumps(results, indent=1))
        return
    for r in results:
        print(r["take"])
        if not r["cameras"]:
            print("  no fixed cameras with 3 or more clip frames")
            continue
        w = r["worst"]
        print("  %d fixed cameras%s, %d shots: %.1f%% off by more than %.0f%% from their camera's median; "
              "worst %+.1f%% (%s, clip frame %s)" % (
                  r["cameras"], " (%d without a logged pose)" % r["cameras_without_pose"] if r["cameras_without_pose"] else "",
                  r["shots"], 100 * r["off_share"], 100 * r["off_threshold"], 100 * w["ratio"], w["camera"], w["frame"]))
        if r["frames_most_off"]:
            print("  clip frames with the most cameras off: " +
                  ", ".join("%d (%d)" % (x["frame"], x["cameras"]) for x in r["frames_most_off"]))
        print("  median over cameras against clip frame 1: min %.4f at %d, max %.4f at %d" % (
            r["by_frame_min"][1], r["by_frame_min"][0], r["by_frame_max"][1], r["by_frame_max"][0]))
        print("  %d one-shot blips of %.1f levels or more" % (len(r["blips"]), r["blip_threshold"]))
        for b in r["blips"][:20]:
            print("    clip frame %-4d %-22s %+.2f" % (b["frame"], b["camera"], b["levels"]))


if __name__ == "__main__":
    main()
