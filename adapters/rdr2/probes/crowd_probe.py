"""Does the session's `crowd` add plausible moving people, riders and wagons at a location, and how many?

Per location: go_to with the crowd off, the people and vehicles within 15/30/60 m (session command population)
and four views (front, right, back, left at 1.6 m, 70 degrees); then `crowd` as the adapter sends it (settings
crowd_*), --settle seconds of the world running, the counts and the four views again, and --later seconds
after that a third set (are they still walking, or standing, gone, piled up?). The answer of `crowd` (how many
of each kind it found in the area and placed) is in the report.

    CAPTURE_INSTANCE=50 CAPTURE_DISPLAY=:102 uv run --project . python -m adapters.rdr2.probes.crowd_probe \
        --locations <pool>/locations.json --ids rdr2-saint-denis-street-wagons-001,rdr2-valentine-main-street-001 \
        [--walkers 10 --riders 3 --wagons 1 --radius 20] [--settle 12] [--later 15] [--restart]

Writes report.json and views_<id>_<phase>_<n>.jpg (and a sheet per location) under out/probes/rdr2_crowd/<stamp>/.
"""
import argparse
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
from adapters.rdr2.adapter import RDR2Adapter  # noqa: E402
from capture import locations  # noqa: E402
from capture import paths as capture_paths  # noqa: E402


def counts(ad, p):
    r = ad.sess.cmd("population", "%.3f %.3f %.3f" % tuple(p))
    return {k: [int(v) for v in r[k].split()] for k in ("peds", "vehicles")}


def views(ad, p, facing, out, tag):
    files = []
    for k, turn in enumerate((0, 90, 180, 270)):
        h = math.radians(facing + turn)
        fwd = [-math.sin(h), math.cos(h), 0.0]
        pos = [p[0], p[1], p[2] + 1.6]
        f = os.path.join(out, "views_%s_%d.bmp" % (tag, k))
        ad.view(pos, fwd, [0.0, 0.0, 1.0], 70.0, f)
        files.append(f)
    return files


def sheet(files, path):
    from PIL import Image
    ims = [Image.open(f).convert("RGB").resize((640, 360)) for f in files]
    rows = len(ims) // 4
    out = Image.new("RGB", (640 * 4, 360 * rows))
    for i, im in enumerate(ims):
        out.paste(im, (640 * (i % 4), 360 * (i // 4)))
    out.save(path, quality=85)
    for f in files:
        os.remove(f)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--locations", default=capture_paths.LOCATIONS)
    ap.add_argument("--ids", required=True)
    ap.add_argument("--walkers", type=int, default=10)
    ap.add_argument("--riders", type=int, default=3)
    ap.add_argument("--wagons", type=int, default=1)
    ap.add_argument("--radius", type=float, default=20.0)
    ap.add_argument("--settle", type=float, default=12.0)
    ap.add_argument("--later", type=float, default=15.0)
    ap.add_argument("--restart", action="store_true")
    a = ap.parse_args(argv)
    out = os.path.join(capture_paths.OUT, "probes", "rdr2_crowd", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out)
    rep = {"args": vars(a), "locations": []}
    ad = RDR2Adapter({"crowd_walkers": 0, "crowd_riders": 0, "crowd_wagons": 0})
    ad.ensure_ready(restart=a.restart)
    ad.open()
    try:
        for lid in a.ids.split(","):
            loc = locations.get(a.locations, lid)
            p, facing = loc["position"], float(loc.get("facing_deg") or 0)
            row = {"id": lid}
            ad.go_to(p, facing)
            ad.set_clock("12:00")
            ad.hide_subject(True)       # as in a take: the player parked above, ignored by everyone
            row["before"] = counts(ad, p)
            files = views(ad, p, facing, out, lid + "_0before")
            r = ad.sess.cmd("crowd", "%.3f %.3f %.3f %.1f %d %d %d" % (p[0], p[1], p[2], a.radius, a.walkers, a.riders, a.wagons),
                            timeout=120)
            row["crowd"] = {k: r.get(k) for k in ("crowd_walkers", "crowd_riders", "crowd_wagons", "kinds", "off_mesh", "crossing")}
            time.sleep(a.settle)
            row["after"] = counts(ad, p)
            files += views(ad, p, facing, out, lid + "_1after")
            time.sleep(a.later)
            row["later"] = counts(ad, p)
            files += views(ad, p, facing, out, lid + "_2later")
            sheet(files, os.path.join(out, "sheet_%s.jpg" % lid))
            ad.sess.cmd("keep", "release")
            ad.hide_subject(False)
            print(json.dumps(row), flush=True)
            rep["locations"].append(row)
            with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
                json.dump(rep, f, indent=1)
    finally:
        ad.close()
    print("report:", os.path.join(out, "report.json"))


if __name__ == "__main__":
    sys.exit(main())
