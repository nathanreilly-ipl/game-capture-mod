"""How a place looks under each of the game's weather presets, from one pose of a take (QC rounds 3-5,
kcd-010/014: Sasau's chimney smoke is saturated blue-violet under cloudless_sunny, the weather takes
hold since 9e34fd7). The presets the game's data names (Data/GameData.pak, level.pak, 2026-12-03):
cloudless_sunny, semicloudy_clear, cloudy_no_rain, cloudy_frequent_showers, foggy_drizzly, foggy_storm.

    uv run --project . python -m adapters.kcd.probes.weather_probe --take <a take folder> [--pose 103]
        [--weathers cloudless_sunny,semicloudy_clear,cloudy_no_rain] [--clock 12:00] [--crop x,y,w,h]
        [--variants "label:cvar=value,cvar=value;label2:..."]   (with the first weather; each set, shot, put back)

At the take's location and clock, each weather set and given clock_settle frames, then the take's shot
number --pose (0-based over its shots) shot as a preview (the world held for it). With --crop (fractions
of the frame) the crop's mean colour and its saturation are printed, to compare the smoke's tint.
Pictures and a sheet under out/probes/kcd_weather/<time>/.
"""
import argparse
import colorsys
import json
import os
import time

import numpy as np
from PIL import Image, ImageDraw

from capture import paths as capture_paths
from adapters.common import frames

from ..adapter import KcdAdapter


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--take", required=True)
    ap.add_argument("--pose", type=int, default=0)
    ap.add_argument("--weathers", default="cloudless_sunny,semicloudy_clear,cloudy_no_rain")
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--crop", default="")
    ap.add_argument("--variants", default="", help="label:cvar=value,...;label2:... shot under the first weather")
    a = ap.parse_args(argv)
    take = json.load(open(os.path.join(a.take, "take.json"), encoding="utf-8"))
    shots = json.load(open(os.path.join(a.take, "shots.json"), encoding="utf-8"))
    every = [sh for st in shots["steps"] for sh in st["shots"]]
    pose = every[a.pose]
    out = os.path.join(capture_paths.OUT, "probes", "kcd_weather", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out)
    ad = KcdAdapter({"weather": "free"})
    ad.ensure_ready(restart=True)
    ad.open()
    loc = take["location"]
    ad.go_to(loc["position"], loc["facing_deg"])
    ad.set_clock(a.clock)
    pics = []
    for w in a.weathers.split(","):
        ad.set_weather(w)
        frames.wait(ad.exchange, int(ad.settings["clock_settle"]))
        p = os.path.join(out, "%s.bmp" % w)
        ad.view(pose["pos"], pose["fwd"], pose["up"], float(pose["vfov_deg"]), p)
        im = Image.open(p).convert("RGB")
        jp = p[:-4] + ".jpg"
        im.save(jp, quality=90)
        os.remove(p)
        line = w
        if a.crop:
            x, y, cw, ch = (float(v) for v in a.crop.split(","))
            W, H = im.size
            c = np.asarray(im.crop((int(x * W), int(y * H), int((x + cw) * W), int((y + ch) * H))), dtype=np.float32) / 255
            r, g, b = (float(v) for v in c.reshape(-1, 3).mean(axis=0))
            hue, sat, val = colorsys.rgb_to_hsv(r, g, b)
            line += "  crop mean rgb %.0f %.0f %.0f  hue %.0f deg  saturation %.2f" % (r * 255, g * 255, b * 255, hue * 360, sat)
        print(line, flush=True)
        pics.append((w, jp))
    if a.variants:
        w0 = a.weathers.split(",")[0]
        ad.set_weather(w0)
        frames.wait(ad.exchange, int(ad.settings["clock_settle"]))
        for spec in [v for v in a.variants.split(";") if v.strip()]:
            label, _, sets = spec.partition(":")
            pairs = [kv.split("=", 1) for kv in sets.split(",") if "=" in kv]
            old = {k: (ad.sess.cmd("cvar", k).data or ["?"])[0] for k, _ in pairs}
            for k, v in pairs:
                ad.sess.cmd("cvar", k, v)
            frames.wait(ad.exchange, 60)
            p = os.path.join(out, "%s.bmp" % label)
            ad.view(pose["pos"], pose["fwd"], pose["up"], float(pose["vfov_deg"]), p)
            for k, v in old.items():
                ad.sess.cmd("cvar", k, v)
            Image.open(p).convert("RGB").save(p[:-4] + ".jpg", quality=90)
            os.remove(p)
            print("%s  %s (were %s)" % (label, sets, old), flush=True)
            pics.append((label, p[:-4] + ".jpg"))
    W, H = 640, 360
    sheet = Image.new("RGB", (W * len(pics), H + 18), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    for i, (w, jp) in enumerate(pics):
        sheet.paste(Image.open(jp).resize((W, H)), (i * W, 18))
        d.text((i * W + 4, 3), w, fill=(230, 230, 230))
    sheet.save(os.path.join(out, "sheet.jpg"), quality=88)
    print("sheet:", os.path.join(out, "sheet.jpg"))


if __name__ == "__main__":
    main()
