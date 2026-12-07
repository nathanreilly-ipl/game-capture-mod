"""Does RedLua fault in GTA V Enhanced at a take's start, and what stops it (capture pool, 209-107,
2026-12-05: lua51.dll+0x5C83 about a minute into a session, after go_to's teleport, crowd and 45 s of
population, in 3 of 4 session starts: two takes before any shot, one scout look; Script Hook V's dialog
then holds the game with the heartbeat stopped)?

Trials of a take's start, the variants taken in turn: a session opened, go_to (teleport, the crowd,
populate_s), the ground, begin_frozen on the take's first shot (keep, the walkers, the freeze), --steps
time steps of 1/30 s with an obstacle list each, end_frozen, the session ended. Variants:
  base     as a take does it;
  gcstop   Lua's collector stopped by eval as the session opens (collectgarbage 'stop'), restarted
           at its end: if the faults are the collector's, none here;
  nocrowd  crowd 0: no walkers placed by the session;
  nokeep   keep_radius 0: nobody around made the session's own at the hold;
  nofreeze no crowd, no keep, no hold: go_to and 600 frames, the session ended;
  jitoff   as base, LuaJIT's compiler off by eval as the session opens (jit.off, jit.flush): if a compiled
           trace corrupts the heap, none here (adaptation_probe.py, 2026-12-06: 0 of 2 faulted, 2 of 4 without);
  noremove as base, the start-of-take clearing lists what holds the cameras but deletes nothing;
  keeplist   keep walks the pools and reads every entity as it does, but marks nobody the session's own;
  keepnotask keep marks them, but sets no walker off again (no TASK_WANDER_STANDARD);
  keepcap    keep marks at most --keep-cap (60).
Every variant that holds the world clears the cameras after begin_frozen as a take does (capture/runner.py's
_clear_cameras: an obstacle list over the whole rig, everything within 1 m of a camera deleted), since
2026-12-07: the pool's faults at Pillbox were there (command 28, 2 of 3) and at keep (1 of 3).
--fresh closes the game after every trial, so each trial is a game's first session (the pool restarts the
game before every take since 2026-12-05).
A gcstop trial's garbage is collected after it: a fault right at the next trial's open belongs to it.
Per trial: faulted or not (a command without an answer, the loader's heartbeat stopped), at which phase
and how long after the session opened, and the Lua state's memory (collectgarbage 'count', KB) at each
phase. After a fault the game is started again.

    CAPTURE_INSTANCE=50 CAPTURE_DISPLAY=:102 uv run --project . python -m adapters.gtav.probes.redlua_fault_probe \
        --take <take dir> [--locations <pool>/locations.json] [--trials 12] [--variants base,gcstop,nocrowd]

Writes report.json under out/probes/gtave_redlua/<stamp>/.

Instance 50 on 209-107, 2026-12-05, Vinewood corner: the game's first session never faulted (4 of 4,
base and nokeep). After a base session (crowd, keep, hold, 20 steps with obstacle lists, release) the next
session faulted within 8-11 s of opening, during its teleport, 2 of 2 (lua51.dll's allocator: the heap was
left corrupt); after a nokeep session the next one ran through (1 of 1). A gcstop session ran through,
holding 2.4 MB of garbage (309 KB at its start, 25 KB/s), and the collector's restart at its end faulted
within 30 s. Not measured: which part of a take start with keep corrupts the heap (redlua_heap_probe.py:
each part alone does not).
Instance 50, 2026-12-06, Vespucci Beach park, --fresh (every trial a game's first session), 10 trials: base 2 of 5
faulted (at keep, 83 s after the open; at an obstacle list during the steps, 118 s) and one more ran through with
the Lua state's memory count reading 1.8e16 KB from the hold on (the allocator's records already broken);
jitoff 0 of 4 (and one game that did not reach story mode, not a fault). With adaptation_probe.py's runs the same
day: compiler on 5 of 9 sessions bad, off 0 of 6. The GTA V session job turns the compiler off since then.
With the compiler off the pool still faulted at two neighbouring spots, 2026-12-07: Pillbox sidewalk crowd 3 of 3
starts (instance 1; once inside keep, twice at command 28, just after it) and Pillbox Hill street 2 of 3
(instance 2, both inside keep), each 59-67 s after RedLua's main(), lua51.dll+0x5C83/+0x5DE2, last native 0x0;
spots 175 m away started clean. Instance 50 the same day at Pillbox sidewalk crowd, fresh games, the pool's code:
base 1 of 11 (inside keep, 83 s after the open), noremove 1 of 3 (inside keep), nokeep 0 of 3, keeplist 0 of 5
(every entity read as keep does, none marked); the start-of-take clearing never faulted (13 runs). So keep, at
about one in seven here against five in six in the pool: too rare here to tell its parts apart. The pool's
sessions open as fast after main() (2-3 s), its mod files are the same; what makes its starts fault more is
not known.
"""
import argparse
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
from adapters.common import redlua  # noqa: E402
from adapters.gtav import launch  # noqa: E402
from adapters.gtav.adapter import GTAVEnhancedAdapter  # noqa: E402
from capture import locations  # noqa: E402
from capture import obstacles as obstacles_mod  # noqa: E402
from capture import runner  # noqa: E402
from capture import paths as capture_paths  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--take", required=True)
    ap.add_argument("--locations", default=capture_paths.LOCATIONS)
    ap.add_argument("--trials", type=int, default=12)
    ap.add_argument("--variants", default="base,gcstop,nocrowd")
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--fresh", action="store_true", help="close the game after every trial")
    ap.add_argument("--keep-cap", type=int, default=60, help="keepcap: how many keep marks at most")
    a = ap.parse_args(argv)
    out = os.path.join(capture_paths.OUT, "probes", "gtave_redlua", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out)
    take = json.load(open(os.path.join(a.take, "take.json"), encoding="utf-8"))
    shots = json.load(open(os.path.join(a.take, "shots.json"), encoding="utf-8"))
    first = shots["steps"][0]["shots"][0]
    all_shots = [s for st in shots["steps"] for s in st["shots"]]
    all_pos = np.array([s["pos"] for s in all_shots])
    centre = shots["placement"]["rig_center_world"]
    reach_m = obstacles_mod.reach(all_pos, centre) + 6.0
    loc = locations.get(a.locations, take["location"]["id"])
    variants = a.variants.split(",")
    rep = {"take": a.take, "location": loc["id"], "steps": a.steps, "trials": []}

    def save():
        with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1)

    for k in range(a.trials):
        variant = variants[k % len(variants)]
        ad = GTAVEnhancedAdapter({"nocrowd": {"crowd": 0}, "nokeep": {"keep_radius": 0.0},
                                  "nofreeze": {"crowd": 0, "keep_radius": 0.0},
                                  "keeplist": {"keep_mode": 1}, "keepnotask": {"keep_mode": 2},
                                  "keepcap": {"keep_max": a.keep_cap}}.get(variant))
        row = {"trial": k + 1, "variant": variant, "memory_kb": {}}
        t_open, phase = None, "start"

        def lua(body):
            with open(os.path.join(ad.sess.exchange, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
                f.write("return function(ctx, native)\n%s\nend\n" % body)
            return ad.sess.cmd("eval", timeout=60).get("r1")

        def mem(label):
            row["memory_kb"][label] = round(float(lua("return collectgarbage('count')")), 1)

        try:
            phase = "game start"
            t0 = time.time()
            ad.ensure_ready(restart=True)
            row["start_s"] = round(time.time() - t0, 1)
            phase = "open"
            ad.open()
            ad.sess.cmd("state")
            t_open = time.time()
            if variant == "gcstop":
                lua("collectgarbage('stop') return 1")
            if variant == "jitoff":
                row["jit"] = lua("if jit then jit.off() jit.flush() return tostring(jit.status()) end return 'no jit'")
            mem("open")
            phase = "go_to"
            ad.go_to(loc["position"], loc["facing_deg"])
            mem("after go_to")
            phase = "clock and ground"
            ad.set_clock(a.clock)
            ad.ground_point(loc["position"])
            ad.hide_subject(True)
            if variant == "nofreeze":
                phase = "wait"
                ad.sess.cmd("wait", 600)
                ad.close()
                row["faulted"] = False
                row["session_s"] = round(time.time() - t_open, 1)
                print("trial %2d %-8s %s" % (k + 1, variant, {x: row[x] for x in row if x not in ("trial", "variant")}), flush=True)
                rep["trials"].append(row)
                save()
                continue
            phase = "begin_frozen"
            ad.begin_frozen(first)
            mem("held")
            if ad.kept:
                row["kept"] = {k: ad.kept[k] for k in ("kept", "kept_people", "kept_vehicles", "listed") if k in ad.kept}
            phase = "clear"
            if variant == "noremove":
                obs = ad.obstacles(centre, reach_m)
                row["cleared"] = {"near": len(obs), "hits": len(obstacles_mod.hits(obs, all_pos, 1.0)), "removed": 0}
            else:
                rec = {}
                try:
                    runner._clear_cameras(ad, all_pos, centre, reach_m, 0.15, print, rec, 1.0, all_shots,
                                          float(getattr(ad, "obstacle_front_m", 0) or 0))
                except runner.Retake as e:
                    rec["retake"] = str(e)
                c = rec.get("cleared") or {}
                row["cleared"] = {"near": c.get("near"), "hits": len(c.get("in_cameras", [])), "removed": c.get("removed"),
                                  "skipped": c.get("skipped"), "retake": rec.get("retake"),
                                  "skipped_why": (getattr(ad, "last_remove", None) or {}).get("skipped_why")}
            mem("cleared")
            phase = "steps"
            for _ in range(a.steps):
                ad.advance(1 / 30)
                ad.obstacles(first["pos"], 40.0)
            mem("after steps")
            phase = "end_frozen"
            ad.end_frozen()
            if variant == "gcstop":
                lua("collectgarbage('restart') return 1")
            phase = "session end"
            ad.close()
            row["faulted"] = False
            row["session_s"] = round(time.time() - t_open, 1)
        except Exception as e:                  # noqa: BLE001 -- a fault shows as a command timing out
            row.update({"faulted": True, "phase": phase, "error": str(e)[:300],
                        "after_open_s": round(time.time() - t_open, 1) if t_open else None,
                        "heartbeat_age_s": round(redlua.heartbeat_age(ad.exchange), 1)})
            try:
                ad.sess = None
                launch.close_game(print, launch.ENHANCED)
            except Exception as e2:             # noqa: BLE001
                row["close_error"] = str(e2)[:200]
        if a.fresh and not row.get("faulted"):
            try:
                ad.sess = None
                launch.close_game(print, launch.ENHANCED)
            except Exception as e2:             # noqa: BLE001
                row["close_error"] = str(e2)[:200]
        print("trial %2d %-8s %s" % (k + 1, variant, {x: row[x] for x in row if x not in ("trial", "variant")}), flush=True)
        rep["trials"].append(row)
        save()
    summary = {}
    for v in variants:
        rows = [r for r in rep["trials"] if r["variant"] == v]
        summary[v] = {"trials": len(rows), "faulted": sum(1 for r in rows if r["faulted"])}
    rep["summary"] = summary
    save()
    try:
        launch.close_game(print, launch.ENHANCED)
    except Exception:                           # noqa: BLE001
        pass
    print("summary: %s\nreport: %s" % (summary, os.path.join(out, "report.json")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
