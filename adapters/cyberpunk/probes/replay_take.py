"""A take again from its own shots.json, through the take loop (capture/runner.py), with adapter
settings changed: the same cameras at the same world poses and clip frames, for a before/after
measurement where the rig provider (the camera-rig repository) is not at hand.

    uv run --project . python -m adapters.cyberpunk.probes.replay_take <take dir> [--label NAME]
        [--set key=value ...]   (adapter settings, JSON values)   [--attr key=value ...]   (adapter attributes
        the take loop reads, e.g. preroll_wait_s=30)   [--last-frame N]

Writes out/takes/replay/<location>/<stamp>_<label>/ (raw frames, capture_log.jsonl, steps.jsonl,
npc_tracks.jsonl, shots.json, take.json); tools/temporal_flicker.py and tools/npc_tracks.py read it.
"""
import argparse
import json
import os
import sys
import time

from capture import paths as capture_paths
from capture import runner

from ..adapter import CyberpunkAdapter


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--label", default="replay")
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--last-frame", type=int, default=0)
    ap.add_argument("--attr", action="append", default=[], help="an adapter attribute the take loop reads, e.g. preroll_wait_s=30")
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    if a.last_frame:
        shots["steps"] = [st for st in shots["steps"] if st["frame"] <= a.last_frame]
        shots["n_shots"] = sum(len(st["shots"]) for st in shots["steps"])
    over = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        try:
            over[k] = json.loads(v)
        except ValueError:
            over[k] = v
    settings = dict(tk["settings"])
    settings["adapter"] = dict(settings.get("adapter") or {}, **over)
    settings.pop("qc_round", None)
    runner.build = lambda rig, placement: shots
    runner.subset = lambda s, *args: s
    runner.select_cameras = lambda s, cams: s
    loc = tk["location"]
    out = os.path.join(capture_paths.OUT, "takes", "replay", loc["id"], time.strftime("%Y%m%d_%H%M%S") + "_" + a.label)
    os.makedirs(out, exist_ok=True)
    job = {"id": "replay-" + a.label, "location": loc, "settings": settings,
           "rig": dict(tk.get("rig_source") or {}, replayed_from=a.take)}
    ad = CyberpunkAdapter(settings["adapter"])
    for kv in a.attr:
        k, v = kv.split("=", 1)
        setattr(ad, k, json.loads(v))
        settings.setdefault("replay_attrs", {})[k] = json.loads(v)
    ad.ensure_ready(restart=False)
    ad.open()
    try:
        take = runner.run_take(ad, job, {"rig": tk.get("rig")}, tk.get("rig_file") or a.take, out,
                               log=lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))
        take["replayed_from"] = a.take
        runner.write_json(os.path.join(out, "take.json"), take)
    finally:
        ad.close()
    print("take:", out)


if __name__ == "__main__":
    main(sys.argv[1:])
