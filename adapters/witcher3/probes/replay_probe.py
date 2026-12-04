"""A take's own shots replayed through the adapter, as capture/runner.py takes them, without a rig
provider (no camera-rig repository needed): for before/after numbers at one place with one rig.

    uv run --project . python -m adapters.witcher3.probes.replay_probe --shots <take>/shots.json
        [--location witcher3-novigrad-docks-001] [--last-frame 10] [--clock 12:00] [--set key=json ...] [--tag name]

The place, clock, the subject hidden, prepare_take, the world held at the first shot, the adapter's
pre-roll, then every clip frame: time steps of 1/fps and each of its shots captured in order. Writes
out/probes/witcher3/replay/<tag>/ with raw/ and capture_log.jsonl (the take's layout), which
tools/temporal_flicker.py, tools/qc_evidence.py and tools/clip_strip.py read.
"""
import argparse
import json
import os
import time

from capture import adapters_registry, paths as capture_paths
from capture import locations as locs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", required=True)
    ap.add_argument("--location", default="witcher3-novigrad-docks-001")
    ap.add_argument("--last-frame", type=int, default=10)
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--set", action="append", default=[], help="adapter setting key=json")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    a = ap.parse_args()
    settings = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        settings[k] = json.loads(v)
    out = os.path.join(capture_paths.OUT, "probes", "witcher3", "replay", a.tag)
    os.makedirs(os.path.join(out, "raw"), exist_ok=True)
    shots = json.load(open(a.shots))
    shots["steps"] = [st for st in shots["steps"] if st["frame"] <= a.last_frame]
    fps = float(shots.get("fps") or 30)
    ad = adapters_registry.get("witcher3")(settings)
    ad.ensure_ready(restart=False)
    ad.open()
    loc = locs.get(os.path.join(capture_paths.OUT, "locations", "locations.json"), a.location)
    ad.enter_place(loc.get("place"))
    ad.go_to(loc["position"], loc.get("facing_deg", 0.0))
    ad.set_clock(a.clock)
    ad.prepare_take(shots)
    log = open(os.path.join(out, "capture_log.jsonl"), "w")
    steps_log = open(os.path.join(out, "steps.jsonl"), "w")
    try:
        ad.hide_subject(True)
        first = shots["steps"][0]["shots"][0]
        ad.begin_frozen(first)
        for _ in range(int(getattr(ad, "preroll_steps", 0))):
            ad.advance(1.0 / fps)
        prev = None
        for st in shots["steps"]:
            if prev is not None:
                for _ in range(st["frame"] - prev):
                    r = ad.advance(1.0 / fps)
                    steps_log.write(json.dumps(dict(r, to_frame=st["frame"])) + "\n")
            prev = st["frame"]
            for sh in st["shots"]:
                ad.set_camera(sh)
                rel = "raw/%s.bmp" % sh["name"]
                info = ad.capture(os.path.join(out, rel), None)
                log.write(json.dumps({"name": sh["name"], "frame": st["frame"], "file": rel, "accepted": True,
                                      "sim_time": info["sim_time"], "problems": info["health"]["problems"]}) + "\n")
                log.flush()
            print("clip frame", st["frame"], "sim", info["sim_time"], flush=True)
        ad.end_frozen()
    finally:
        log.close()
        steps_log.close()
        ad.hide_subject(False)
    json.dump({"settings": settings, "shots": a.shots, "last_frame": a.last_frame, "location": a.location},
              open(os.path.join(out, "replay.json"), "w"), indent=1)
    print("saved", out)


if __name__ == "__main__":
    main()
