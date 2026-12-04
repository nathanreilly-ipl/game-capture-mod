"""What an engine option does to the picture: a take's shots captured in one held instant with options
set phase by phase (QC cyberpunk-039: a blown-out starburst on a car's headlight in some poses of a sweep).

    uv run --project . python -m adapters.cyberpunk.probes.options_probe <take dir> --shots NAME[,NAME]
        --phases "base:;nobloom:Developer/FeatureToggles/Bloom=false;noflares:Developer/FeatureToggles/ImageBasedFlares=false"

A phase is label:Category/Key=value[,Category/Key=value...]; each phase starts from the game's own values.
Writes out/probes/cyberpunk_options/<location>/: every capture as JPEG, a sheet per shot (phases side by
side) and report.json (mean brightness, the share of pixels at 250 or more, and the mean difference to
the first phase).
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--shots", required=True)
    ap.add_argument("--phases", required=True)
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    by = {s["name"]: s for st in shots["steps"] for s in st["shots"]}
    want = [by[n] for n in a.shots.split(",")]
    phases = []
    for ph in a.phases.split(";"):
        label, _, opts = ph.partition(":")
        phases.append((label, [o.split("=", 1) for o in opts.split(",") if o]))
    ad = CyberpunkAdapter({})
    ad.ensure_ready(restart=False)
    ad.open()
    loc = tk["location"]
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_options", loc["id"])
    os.makedirs(out, exist_ok=True)
    rep = {"take": a.take, "phases": [p[0] for p in phases], "shots": {}}
    imgs = {s["name"]: [] for s in want}
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        ad.begin_frozen(want[0])
        for label, opts in phases:
            for path_key, value in opts:
                cat, key = path_key.split("/", 1) if path_key.count("/") == 1 else path_key.rsplit("/", 1)
                print(label, "set", cat, key, value, ad.sess.cmd("option", "set %s %s %s" % (cat, key, value)).get("option"))
            for s in want:
                ad.set_camera(s)
                p = os.path.join(out, "%s_%s.bmp" % (s["name"], label))
                ad.capture(p, None)
                img = Image.open(p).convert("RGB")
                img.save(p[:-4] + ".jpg", quality=92)
                os.remove(p)
                imgs[s["name"]].append(img)
            for path_key, value in opts:   # back to the game's own value before the next phase
                cat, key = path_key.split("/", 1) if path_key.count("/") == 1 else path_key.rsplit("/", 1)
                was = {"true": "false", "false": "true"}.get(value)
                if was:
                    ad.sess.cmd("option", "set %s %s %s" % (cat, key, was))
    finally:
        ad.close()
    for n, lst in imgs.items():
        arr = [np.asarray(i, dtype=np.float32) for i in lst]
        rep["shots"][n] = [{"phase": phases[i][0], "mean": round(float(x.mean()), 2),
                            "share_250": round(float((x.max(axis=2) >= 250).mean()), 5),
                            "diff_to_first": round(float(np.abs(x - arr[0]).mean()), 3)} for i, x in enumerate(arr)]
        w, h = lst[0].size
        sheet = Image.new("RGB", (w // 2 * len(lst), h // 2))
        for i, im in enumerate(lst):
            sheet.paste(im.resize((w // 2, h // 2)), (i * w // 2, 0))
        sheet.save(os.path.join(out, "sheet_%s.jpg" % n), quality=90)
    print(json.dumps(rep, indent=1))
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(rep, f, indent=1)


if __name__ == "__main__":
    main(sys.argv[1:])
