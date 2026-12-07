"""A held world at one shot of a take, driven by files: for exploring the script API on the very scene a
reviewer saw (QC round 16, cyberpunk-092/100: the smoker's smoke and the Kabuki pole's sparks).

    uv run --project . python -m adapters.cyberpunk.probes.held_driver <take dir> --shot NAME [--dir D]

Goes to the take's location and clock, prepares the take, holds the world as a take does and sets the camera at
the shot. Then it waits for files in D/in (default out/probes/cyberpunk_held/<location>/): NNN.lua is run in the
session (repl.run: out(), after(), ASYNC/done() work) and its output written to D/out/NNN.txt; NNN.cap (its text a
shot name, or empty for --shot) captures that shot to D/out/NNN.jpg; NNN.step (a count) advances the world that many
1/30 s steps as a take does; NNN.end ends the session. The world stays held
the whole time, so captures before and after a change are of one instant.
"""
import argparse
import json
import os
import sys
import time

from PIL import Image

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter
from . import repl


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--shot", required=True)
    ap.add_argument("--dir")
    ap.add_argument("--settings", default="{}", help="adapter settings (JSON) on top of the take's")
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    by = {s["name"]: s for st in shots["steps"] for s in st["shots"]}
    loc = tk["location"]
    d = a.dir or os.path.join(capture_paths.OUT, "probes", "cyberpunk_held", loc["id"])
    din, dout = os.path.join(d, "in"), os.path.join(d, "out")
    os.makedirs(din, exist_ok=True)
    os.makedirs(dout, exist_ok=True)
    settings = dict((tk.get("settings") or {}).get("adapter") or {})
    settings.update(json.loads(a.settings))
    ad = CyberpunkAdapter(settings)
    ad.ensure_ready(restart=False)
    ad.open()
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        ad.begin_frozen(by[a.shot])
        open(os.path.join(d, "ready"), "w").write(time.strftime("%H:%M:%S"))
        print("ready", d, flush=True)
        while True:
            names = sorted(os.listdir(din))
            if not names:
                time.sleep(0.5)
                continue
            n = names[0]
            p = os.path.join(din, n)
            body = open(p, encoding="utf-8").read()
            os.remove(p)
            stem, ext = os.path.splitext(n)
            if ext == ".end":
                break
            try:
                if ext == ".lua":
                    st, got = repl.run(body, ad.sess, timeout=120)
                    open(os.path.join(dout, stem + ".txt"), "w").write(got)
                elif ext == ".step":
                    n_steps = int(body.split()[0]) if body.strip() else 1
                    for _ in range(n_steps):
                        ad.advance(1.0 / 30)
                    open(os.path.join(dout, stem + ".txt"), "w").write("stepped %d x 1/30 s, instant %s\n" % (n_steps, ad.instant()))
                elif ext == ".cap":
                    shot = by[body.strip() or a.shot]
                    ad.set_camera(shot)
                    bmp = os.path.join(dout, stem + ".bmp")
                    probs = ad.capture(bmp, None)
                    Image.open(bmp).convert("RGB").save(bmp[:-4] + ".jpg", quality=92)
                    os.remove(bmp)
                    open(os.path.join(dout, stem + ".txt"), "w").write("captured %s %s\n" % (shot["name"], probs))
            except Exception as e:  # keep the held world for the next file
                open(os.path.join(dout, stem + ".txt"), "w").write("ERROR %r\n" % (e,))
            print("done", n, flush=True)
    finally:
        ad.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
