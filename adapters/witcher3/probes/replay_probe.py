"""A take's own shots replayed through the adapter, as capture/runner.py takes them, without a rig
provider (no camera-rig repository needed): for before/after numbers at one place with one rig.

    uv run --project . python -m adapters.witcher3.probes.replay_probe --shots <take>/shots.json
        [--location witcher3-novigrad-docks-001] [--last-frame 10] [--clock 12:00] [--set key=json ...] [--tag name]

The place, clock, the subject hidden, prepare_take, the world held at the first shot, the adapter's
pre-roll, then every clip frame: time steps of 1/fps and each of its shots captured in order. Writes
out/probes/witcher3/replay/<tag>/ with raw/ and capture_log.jsonl (the take's layout), which
tools/temporal_flicker.py, tools/qc_evidence.py and tools/clip_strip.py read; with --bones also
bones.jsonl (who of the people near the rig moved their bodies: probes/bone_probe.py --take).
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
    ap.add_argument("--bones", type=float, default=0.0,
                    help="metres: at every clip frame, the head and hand bones of the people within this of the rig's "
                         "centre into bones.jsonl (cm_bones; probes/bone_probe.py reads it with --take)")
    ap.add_argument("--lairs", type=float, default=0.0,
                    help="metres: the bird lairs (cm_lairs) within this of the rig's centre, listed with their groups at "
                         "the start and at every clip frame into lairs.jsonl (witcher3-041)")
    ap.add_argument("--lairs-off", action="store_true", help="with --lairs: their birds despawned and kept off for the take")
    ap.add_argument("--birds", type=float, default=0.0,
                    help="metres: the game's bird managers (cm_birds) within this of the rig's centre and their birds, "
                         "at the start and at every clip frame into birds.jsonl (witcher3-041)")
    ap.add_argument("--birds-free", action="store_true",
                    help="the birds' spawning not held during the take (as before 2026-12-04: a before/after probe)")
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
    bones_log = open(os.path.join(out, "bones.jsonl"), "w")
    centre = [sum(sh["pos"][k] for st in shots["steps"] for sh in st["shots"]) /
              sum(1 for st in shots["steps"] for sh in st["shots"]) for k in range(3)]
    lairs_log = open(os.path.join(out, "lairs.jsonl"), "w")

    def lairs(frame, disable=0):
        if a.lairs:
            r = ad.sess.cmd("lairs", float(centre[0]), float(centre[1]), float(centre[2]), a.lairs, disable, 1, timeout=20)
            lairs_log.write(json.dumps({"frame": frame, "text": r.text, "lairs": r.data}) + "\n")
            lairs_log.flush()
            print("lairs at", frame, r.text, *r.data, sep="\n  ")
    birds_log = open(os.path.join(out, "birds.jsonl"), "w")

    def birds(frame, hold=0):
        if a.birds:
            r = ad.sess.cmd("birds", float(centre[0]), float(centre[1]), float(centre[2]), a.birds, hold, timeout=20)
            birds_log.write(json.dumps({"frame": frame, "text": r.text, "managers": r.data}) + "\n")
            birds_log.flush()
            print("birds at", frame, r.text, *r.data, sep="\n  ")
    try:
        lairs("start", 1 if a.lairs_off else 2)
        ad.hide_subject(True)
        first = shots["steps"][0]["shots"][0]
        ad.begin_frozen(first)
        if a.birds_free:
            ad.sess.cmd("birds", 0.0, 0.0, 0.0, 0.0, 2)
        birds("start")
        for _ in range(int(getattr(ad, "preroll_steps", 0))):
            ad.advance(1.0 / fps)
        prev = None
        for st in shots["steps"]:
            if prev is not None:
                for _ in range(st["frame"] - prev):
                    r = ad.advance(1.0 / fps)
                    steps_log.write(json.dumps(dict(r, to_frame=st["frame"])) + "\n")
            prev = st["frame"]
            lairs(st["frame"])
            birds(st["frame"])
            if a.bones:
                r = ad.sess.cmd("bones", float(centre[0]), float(centre[1]), float(centre[2]), a.bones, timeout=20)
                bones_log.write(json.dumps({"frame": st["frame"], "people": r.data}) + "\n")
                bones_log.flush()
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
        bones_log.close()
        lairs_log.close()
        birds_log.close()
        ad.hide_subject(False)
    json.dump({"settings": settings, "shots": a.shots, "last_frame": a.last_frame, "location": a.location},
              open(os.path.join(out, "replay.json"), "w"), indent=1)
    print("saved", out)


if __name__ == "__main__":
    main()
