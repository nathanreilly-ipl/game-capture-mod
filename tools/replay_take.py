"""A take again from its own shots.json, through the take loop (capture/runner.py), with adapter settings or
attributes changed: the same cameras at the same world poses and clip frames, for a before/after measurement
where the rig provider (the camera-rig repository) is not at hand. Game-agnostic (the adapter from the take's
game, capture/adapters_registry.py); the game must be running with nothing else using it.

    uv run --project . python tools/replay_take.py <take dir> [--game <game>] [--label NAME]
        [--set key=value ...]   (adapter settings, JSON values)   [--attr key=value ...]   (adapter attributes
        the take loop reads, e.g. preroll_views=true preroll_steps=150)   [--last-frame N]   [--restart]
        [--cameras REGEX]   (only the shots whose camera matches, e.g. 'temporal|freecam' for the fixed rings)

Writes out/takes/replay/<location>/<stamp>_<label>/ (raw frames, capture_log.jsonl, steps.jsonl,
npc_tracks.jsonl, shots.json, take.json); tools/camera_brightness.py, temporal_flicker.py and npc_tracks.py
read it. (Cyberpunk's probes/replay_take.py is this with the game fixed.)
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from capture import adapters_registry  # noqa: E402
from capture import paths as capture_paths  # noqa: E402
from capture import runner  # noqa: E402


def _value(v):
    try:
        return json.loads(v)
    except ValueError:
        return v


def main(argv=None, game=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("take")
    ap.add_argument("--game", default=game, help="the adapter (default: the take's game)")
    ap.add_argument("--label", default="replay")
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--last-frame", type=int, default=0)
    ap.add_argument("--attr", action="append", default=[], help="an adapter attribute the take loop reads, e.g. preroll_wait_s=30")
    ap.add_argument("--restart", action="store_true", help="start the game (again) first")
    ap.add_argument("--cameras", help="only shots whose camera name matches this regular expression")
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    if a.last_frame:
        shots["steps"] = [st for st in shots["steps"] if st["frame"] <= a.last_frame]
    if a.cameras:
        want = re.compile(a.cameras)
        for st in shots["steps"]:
            st["shots"] = [sh for sh in st["shots"] if want.search(sh["name"].split("_", 1)[1].rsplit("_", 1)[0])]
        shots["steps"] = [st for st in shots["steps"] if st["shots"]]
    shots["n_shots"] = sum(len(st["shots"]) for st in shots["steps"])
    over = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        over[k] = _value(v)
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
    ad = adapters_registry.get(a.game or tk["game"])(settings["adapter"])
    for kv in a.attr:
        k, v = kv.split("=", 1)
        setattr(ad, k, _value(v))
        settings.setdefault("replay_attrs", {})[k] = _value(v)
    ad.ensure_ready(restart=a.restart)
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
    main()
