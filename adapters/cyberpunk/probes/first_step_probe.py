"""What makes a take's clip frame 1 differ from the frames after it? (QC cyberpunk-049/045: the first clip
step changes 2-2.5 times as much as later ones in every camera of every take; at the Cherry Blossom Market
the "ALL FOODS" billboard's lit overlay and the dispenser's screen are lit in clip frame 1 and dark from
clip frame 2 on, at Badlands the bushes' and grass's shading differs.)

The take's start is done as the take loop does it (go to the place, clock, prepare_take, hide, begin_frozen
with its metering and the held clock, the pre-roll with its views), then a program of operations at one
of the take's cameras (--cam, a shot name from the capture log):

    shot:LABEL   capture the camera (adapter.capture: settle, frames averaged)
    hold:N       N frames with the world held
    sleep:S      S seconds of real time, world held
    step         one time step of 1/30 s, as the take loop's (adapter.advance), the camera set back after
    preroll      the take loop's pre-roll (preroll_steps with preroll_views); "preroll:N" N steps, no views
    set:K=V      an adapter setting (JSON value)
    opt:C/K=V    an engine option, as the session's option command takes it ("opt:Editor/ReSTIRGI Enable=false")
    view:NAME    the camera to another of the take's shots (later shots and steps use it)

    uv run --project . python -m adapters.cyberpunk.probes.first_step_probe <take dir> --cam t001_near_temporal_16_000
        --program "preroll,shot:a,shot:b,step,shot:c,step,shot:d" [--box x0,y0,x1,y1]

Prints every shot's mean brightness, its mean absolute difference to every other shot (levels of 255, at
640x360) and inside --box (fractions of the frame); pictures under out/probes/cyberpunk_first_step/<stamp>/.
"""
import argparse
import json
import os
import sys
import time

import numpy as np
from PIL import Image

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter


def preroll_views(shots, n):
    seen, views = set(), []
    for st in shots["steps"]:
        for sh in st["shots"]:
            cam = sh["name"].split("_", 1)[1].rsplit("_", 1)[0]
            if cam not in seen or (st["frame"] % 6 == 0 and "moving" in cam):
                seen.add(cam)
                views.append(sh)
    return views[:max(0, n - 2)]


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--cam", required=True)
    ap.add_argument("--program", required=True)
    ap.add_argument("--box", default="0,0,0.32,0.23")
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--label", default="")
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    by = {s["name"]: s for st in shots["steps"] for s in st["shots"]}
    cam = by[a.cam]
    first = shots["steps"][0]["shots"][0]
    over = {k: json.loads(v) for k, v in (kv.split("=", 1) for kv in a.set)}
    ad = CyberpunkAdapter(over)
    ad.ensure_ready(restart=False)
    ad.open()
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_first_step", time.strftime("%Y%m%d_%H%M%S") + a.label)
    os.makedirs(out, exist_ok=True)
    loc = tk["location"]
    pics, log = {}, []
    t0 = time.time()

    def note(s):
        line = "%7.1f s  %s" % (time.time() - t0, s)
        print(line, flush=True)
        log.append(line)
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        ad.begin_frozen(first)
        note("held; exposure %s" % (ad.exposure,))
        for op in a.program.split(","):
            verb, _, arg = op.partition(":")
            if verb == "preroll":
                n = int(arg) if arg else int(ad.preroll_steps)
                views = preroll_views(shots, n) if not arg else []
                for i in range(n):
                    if views:
                        ad.set_camera(views[i] if i < len(views) else first)
                    ad.advance(1.0 / 30)
                if views:
                    ad.set_camera(first)
                note("preroll %d steps (%d views)" % (n, len(views)))
            elif verb == "shot":
                ad.set_camera(cam)
                path = os.path.join(out, arg + ".bmp")
                info = ad.capture(path, None)
                pics[arg] = np.asarray(Image.open(path).convert("RGB").resize((640, 360), Image.BOX), dtype=np.float32)
                note("shot %s  mean %.2f  sim %s  problems %s" % (arg, pics[arg].mean(), info.get("sim_time"),
                                                               info["health"]["problems"]))
            elif verb == "hold":
                ad.wait_frames(int(arg))
                note("held %s frames" % arg)
            elif verb == "sleep":
                time.sleep(float(arg))
                note("slept %s s" % arg)
            elif verb == "step":
                r = ad.advance(1.0 / 30)
                ad.set_camera(cam)
                note("step %.6f s in %d frames" % (r["advanced_s"], r["ticks"]))
            elif verb == "opt":
                name, _, v = arg.partition("=")
                cat, key = name.split(" ", 1)
                note("option %s %s -> %s" % (cat, key, ad.sess.cmd("option", "set %s %s %s" % (cat, key, v)).get("option")))
            elif verb == "view":
                cam = by[arg]
                ad.set_camera(cam)
                note("camera %s" % arg)
            elif verb == "set":
                k, _, v = arg.partition("=")
                ad.settings[k] = json.loads(v)
                note("set %s=%s" % (k, v))
            else:
                raise SystemExit("unknown operation " + op)
    finally:
        ad.close()
    x0, y0, x1, y1 = (float(v) for v in a.box.split(","))
    names = list(pics)
    H, W = 360, 640
    box = (slice(int(y0 * H), int(y1 * H)), slice(int(x0 * W), int(x1 * W)))
    note("difference, whole frame / inside the box %s (levels of 255):" % a.box)
    note("%-8s" % "" + "".join("%14s" % n for n in names))
    for n in names:
        note("%-8s" % n + "".join("%7.2f/%6.2f" % (np.abs(pics[n] - pics[m]).mean(), np.abs(pics[n][box] - pics[m][box]).mean())
                                  for m in names))
    with open(os.path.join(out, "report.txt"), "w") as f:
        f.write("\n".join([" ".join(sys.argv)] + log) + "\n")
    print("pictures:", out)


if __name__ == "__main__":
    main(sys.argv[1:])
