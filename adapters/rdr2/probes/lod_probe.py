"""Does a far ridge's detail level switch between time steps or within one held instant, and on what
(farm yard cattle take, 2026-12-05: a mountain knob 0.08-0.12 across camera 13's frame swapped between a dark
low-detail shape and a pale outcrop in 49 of 120 clip frames of far_temporal_13 and 37 of near_temporal_13,
shot right after it; every clip frame pale in near was pale in far; not tied to the shot's time since the
step, the step's ticks or their parity)?

At a take's location, frozen on its first shot as a take is (begin_frozen), after --preroll steps: a held
phase (camera A, camera B, the away camera, A, A again after --hold-ticks, B), then --steps time steps of
1/fps, after each A then B, and every --away-every steps the away camera and A again. Each shot's region (--box,
fractions of the frame) is compared with the take's own pictures of that camera in both states (--ref-dark,
--ref-pale clip frames): the label is the nearer one.

    uv run --project . python -m adapters.rdr2.probes.lod_probe --take <take dir> \
        [--a far_temporal_13 --b near_temporal_13 --away far_temporal_29] [--box 0.08,0.08,0.04,0.07] \
        [--ref-dark 1 --ref-pale 2] [--steps 40]

Prints a line per step; writes report.json and the crops (strip.png) under out/probes/rdr2_lod/<stamp>/.
"""
import argparse
import json
import os
import sys
import time

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "tools"))
from adapters.rdr2.adapter import RDR2Adapter  # noqa: E402
from capture import locations  # noqa: E402
from capture import paths as capture_paths  # noqa: E402
from take_frames import frame_file, logged  # noqa: E402


def crop(path, box):
    im = Image.open(path).convert("RGB")
    W, H = im.size
    x, y, w, h = box
    return im.crop((int(x * W), int(y * H), int((x + w) * W), int((y + h) * H)))


def take_crop(take, cam, frame, box):
    for e in logged(take):
        if e.get("accepted") and e["frame"] == frame and e["name"].split("_", 1)[1].rsplit("_", 1)[0] == cam:
            p = frame_file(take, e["file"])
            if p:
                return crop(p, box)
    raise SystemExit("no frame of %s at clip frame %d in %s" % (cam, frame, take))


def shot_of(shots, cam):
    for s in shots["steps"][0]["shots"]:
        if s["name"].split("_", 1)[1].rsplit("_", 1)[0] == cam:
            return s
    raise SystemExit("no shot of %s in clip frame 1" % cam)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--take", required=True)
    ap.add_argument("--locations", default=capture_paths.LOCATIONS)
    ap.add_argument("--a", default="far_temporal_13")
    ap.add_argument("--b", default="near_temporal_13")
    ap.add_argument("--away", default="far_temporal_29")
    ap.add_argument("--box", default="0.08,0.08,0.04,0.07")
    ap.add_argument("--ref-dark", type=int, default=1)
    ap.add_argument("--ref-pale", type=int, default=2)
    ap.add_argument("--ref-pale-b", type=int, default=8)
    ap.add_argument("--preroll", type=int, default=45)
    ap.add_argument("--steps", type=int, default=40)
    ap.add_argument("--away-every", type=int, default=5)
    ap.add_argument("--hold-ticks", type=int, default=600)
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--set", action="append", default=[], help="adapter setting k=v (JSON value)")
    ap.add_argument("--lua", help="a Lua body (function(ctx, native); X, Y, Z are the location) run once after the "
                    "preroll, before the held phase: e.g. SET_HD_AREA, LOAD_SCENE_START_SPHERE")
    ap.add_argument("--step-lua", help="the same, run after every time step")
    ap.add_argument("--label", default="")
    a = ap.parse_args(argv)
    out = os.path.join(capture_paths.OUT, "probes", "rdr2_lod", time.strftime("%Y%m%d_%H%M%S") + ("_" + a.label if a.label else ""))
    os.makedirs(out)
    box = [float(v) for v in a.box.split(",")]
    take = json.load(open(os.path.join(a.take, "take.json"), encoding="utf-8"))
    shots = json.load(open(os.path.join(a.take, "shots.json"), encoding="utf-8"))
    fps = float(shots.get("fps") or 30)
    cams = {"A": shot_of(shots, a.a), "B": shot_of(shots, a.b), "away": shot_of(shots, a.away)}
    refs = {"A": (np.asarray(take_crop(a.take, a.a, a.ref_dark, box), np.float32),
                  np.asarray(take_crop(a.take, a.a, a.ref_pale, box), np.float32)),
            "B": (np.asarray(take_crop(a.take, a.b, a.ref_dark, box), np.float32),
                  np.asarray(take_crop(a.take, a.b, a.ref_pale_b, box), np.float32))}
    settings = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        settings[k] = json.loads(v)
    ad = RDR2Adapter(settings or None)
    for i in range(60):
        try:
            ad.ensure_ready(restart=False)
            break
        except Exception:                   # noqa: BLE001 -- AdapterError until the loader beats again
            if i == 59:
                raise
            time.sleep(2)
    ad.open()
    rows, strip, n = [], [], [0]

    def lua(body, loc):
        x, y, z = (float(v) for v in loc["position"][:3])
        with open(os.path.join(ad.sess.exchange, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
            f.write("return function(ctx, native)\nlocal X, Y, Z = %.3f, %.3f, %.3f\n%s\nend\n" % (x, y, z, body))
        r = ad.sess.cmd("eval", timeout=600)
        return [r[k] for k in sorted((k for k in r if k[:1] == "r" and k[1:].isdigit()), key=lambda k: int(k[1:]))]

    def shoot(key, phase, step):
        ad.set_camera(cams[key])
        n[0] += 1
        p = os.path.join(out, "%04d.bmp" % n[0])
        info = ad.capture(p, int(ad.settings["settle"]))
        c = crop(p, box)
        os.remove(p)
        row = {"n": n[0], "phase": phase, "step": step, "camera": key, "game_timer": info["game_timer"]}
        if key in refs:
            g = np.asarray(c, np.float32)
            dd, dp = (float(np.abs(g - r).mean()) for r in refs[key])
            row.update({"mean": round(float(g.mean()), 2), "d_dark": round(dd, 2), "d_pale": round(dp, 2),
                        "state": "pale" if dp < dd else "dark"})
            strip.append((key, step, row["state"], c))
        rows.append(row)
        return row

    report = {"take": a.take, "box": box, "cameras": {"A": a.a, "B": a.b, "away": a.away}, "settings": settings,
              "step_lua": a.step_lua}
    try:
        loc = locations.get(a.locations, take["location"]["id"])
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(a.clock)
        ad.hide_subject(True)
        ad.begin_frozen(shots["steps"][0]["shots"][0])
        try:
            for _ in range(a.preroll):
                ad.advance(1 / fps)
            if a.lua:
                report["lua"] = {"body": a.lua, "answer": lua(a.lua, loc)}
                print("lua: %s" % report["lua"]["answer"], flush=True)
            held = [shoot("A", "held", 0)["state"], shoot("B", "held", 0)["state"]]
            shoot("away", "held", 0)
            held.append(shoot("A", "held", 0)["state"])
            ad.wait_frames(a.hold_ticks)
            held += [shoot("A", "held", 0)["state"], shoot("B", "held", 0)["state"]]
            print("held: A B (away) A (+%d ticks) A B -> %s" % (a.hold_ticks, held), flush=True)
            report["held"] = held
            seq = {"A": "", "B": "", "A_after_away": ""}
            for k in range(1, a.steps + 1):
                ad.advance(1 / fps)
                if a.step_lua:
                    lua(a.step_lua, loc)
                ra, rb = shoot("A", "step", k), shoot("B", "step", k)
                seq["A"] += "P" if ra["state"] == "pale" else "."
                seq["B"] += "P" if rb["state"] == "pale" else "."
                extra = ""
                if a.away_every and k % a.away_every == 0:
                    shoot("away", "step", k)
                    r2 = shoot("A", "step", k)
                    seq["A_after_away"] += "P" if r2["state"] == "pale" else "."
                    extra = "; A after away %s" % r2["state"]
                print("step %3d: A %s (%.1f/%.1f) B %s%s" % (k, ra["state"], ra["d_dark"], ra["d_pale"], rb["state"], extra), flush=True)
            report["sequences"] = seq
            pa, pb = seq["A"].count("P"), seq["B"].count("P")
            report["summary"] = {"steps": a.steps, "A_pale": pa, "B_pale": pb,
                                 "B_pale_not_A": sum(1 for x, y in zip(seq["A"], seq["B"]) if y == "P" and x != "P"),
                                 "A_changed_after_away": sum(1 for i, ch in enumerate(seq["A_after_away"])
                                                             if ch != seq["A"][(i + 1) * a.away_every - 1])}
            print("summary: %s\nA %s\nB %s" % (report["summary"], seq["A"], seq["B"]), flush=True)
        finally:
            ad.end_frozen()
    finally:
        report["rows"] = rows
        with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
        if strip:
            cw, ch = strip[0][3].size
            cols = 20
            sheet = Image.new("RGB", (cw * cols, ch * ((len(strip) + cols - 1) // cols)))
            for i, (_, _, _, c) in enumerate(strip):
                sheet.paste(c.resize((cw, ch)), ((i % cols) * cw, (i // cols) * ch))
            sheet.save(os.path.join(out, "strip.png"))
        ad.close()
    print("report: %s" % os.path.join(out, "report.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
