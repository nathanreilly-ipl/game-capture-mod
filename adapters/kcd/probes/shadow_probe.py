"""What casts the black shadow at a take's rig? (QC round 3, kcd-008/009: a near-black, hard-edged
quadrilateral about 4 m across lies on the ground at Talmberg's rig in every pose of the near sweep
and every clip frame, in round 2 as well; nothing in view casts it, and Rattay and Sasau have none.)

    uv run --project . python -m adapters.kcd.probes.shadow_probe --take <a take folder> [--clocks 12:00,9:00]

At the take's location and clock, the same views in each state: the take's first pose, a camera 8 m
above the rig looking down, one at the rig looking straight up, and one 12 m south looking at it.
States: `ghost` (as in a take: hidden, perceived by nobody, held), `visible` (the player shown, the
world held), `away` (the player 60 m away, the spot looked at from the same poses). A shadow that
goes with the player is his; one that stays is the world's, and the camera looking up shows whether
anything visible hangs above. Each clock in --clocks moves the sun: where the shadow moves tells
the caster's direction and height. Pictures and a sheet under out/probes/kcd_shadow/<time>/.
"""
import argparse
import json
import os
import time

import numpy as np
from PIL import Image, ImageDraw

from capture import paths as capture_paths
from adapters.common import frames

from ..adapter import KcdAdapter


def unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def look(pos, target, up_hint=(0, 0, 1)):
    f = unit(np.asarray(target, float) - np.asarray(pos, float))
    hint = np.asarray(up_hint, float)
    if abs(float(np.dot(f, unit(hint)))) > 0.98:
        hint = np.array([0.0, 1.0, 0.0])
    r = unit(np.cross(f, hint))
    u = np.cross(r, f)
    return [list(map(float, pos)), list(map(float, f)), list(map(float, u))]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--take", required=True)
    ap.add_argument("--clocks", default="")
    ap.add_argument("--states", default="ghost,visible,away")
    a = ap.parse_args(argv)
    take = json.load(open(os.path.join(a.take, "take.json"), encoding="utf-8"))
    shots = json.load(open(os.path.join(a.take, "shots.json"), encoding="utf-8"))
    first = shots["steps"][0]["shots"][0]
    loc = take["location"]
    c = np.asarray(loc["position"], float)
    views = {
        "first_pose": (first["pos"], first["fwd"], first["up"], float(first["vfov_deg"])),
        "down_8m": look(c + [0.0, -0.5, 8.0], c) + [70.0],
        "up": look(c + [0.0, 0.0, 1.6], c + [0.0, 0.3, 20.0]) + [90.0],
        "south_12m": look(c + [0.0, -12.0, 4.0], c) + [60.0],
    }
    clocks = [v for v in a.clocks.split(",") if v] or [take.get("clock") or "12:00"]
    out = os.path.join(capture_paths.OUT, "probes", "kcd_shadow", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out)
    ad = KcdAdapter()
    ad.ensure_ready(restart=True)
    ad.open()
    pics = []
    try:
        for clock in clocks:
            for state in a.states.split(","):
                ad.go_to(list(c), loc["facing_deg"])
                ad.set_clock(clock)
                if state == "away":
                    ad.sess.cmd("teleport", float(c[0] + 60), float(c[1]), float(c[2]) + 5.0, 0.0)
                    frames.wait(ad.exchange, 60)
                if state in ("ghost", "away"):
                    ad.hide_subject(True)
                else:                               # visible: the player shown, the world held
                    ad.sess.cmd("hud", 0)
                    time.sleep(2.0)
                    ad.sess.cmd("freeze")
                    frames.wait(ad.exchange, 5)
                    ad.frozen = True
                st = ad.sess.state()
                for name, (pos, fwd, up, vfov) in views.items():
                    ad._pose(pos, fwd, up, vfov)
                    p = os.path.join(out, "%s_%s_%s.bmp" % (clock.replace(":", ""), state, name))
                    ad._shoot(p, ad.settings["first_settle"], "probe")
                    jp = p[:-4] + ".jpg"
                    Image.open(p).convert("RGB").save(jp, quality=88)
                    os.remove(p)
                    pics.append((clock, state, name, jp))
                    print(clock, state, name, "player", st.get("player"), flush=True)
                if state == "visible":
                    ad.sess.cmd("unfreeze")
                    ad.sess.cmd("hud", 1)
                    ad.frozen = False
                else:
                    ad.hide_subject(False)
    finally:
        try:
            if ad.subject_hidden or ad.frozen:
                ad.hide_subject(False)
        except Exception:
            pass
    # a sheet: one row per clock and state, one column per view
    rows = sorted({(cl, s) for cl, s, _, _ in pics}, key=lambda t: (clocks.index(t[0]), a.states.split(",").index(t[1])))
    cols = list(views)
    W, H = 480, 270
    sheet = Image.new("RGB", (W * len(cols), (H + 18) * len(rows)), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    for ri, (cl, s) in enumerate(rows):
        for ci, v in enumerate(cols):
            p = next((q for c2, s2, n2, q in pics if (c2, s2, n2) == (cl, s, v)), None)
            if p:
                sheet.paste(Image.open(p).resize((W, H)), (ci * W, ri * (H + 18) + 18))
            d.text((ci * W + 4, ri * (H + 18) + 3), "%s %s %s" % (cl, s, v), fill=(230, 230, 230))
    sheet.save(os.path.join(out, "sheet.jpg"), quality=88)
    print("sheet:", os.path.join(out, "sheet.jpg"))


if __name__ == "__main__":
    main()
