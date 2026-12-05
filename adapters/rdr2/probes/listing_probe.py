"""Why the obstacle list loses people in a held world (RDR2 park path take, 2026-12-04: 71 people listed at
clip frame 19, 59 at 20, 69 at 21, 57 at 50, 50 at 52; the people missing from the list stayed in the pictures,
e.g. the man behind the fence at 11.97 m in near_temporal_22 from frame 19 to 100, listed only at 1-19 and 52-95).

At the location, frozen on the take's first shot, after --preroll steps, then after each of --steps time steps
of 1/30 s: every ped of the game's pool (RedLua's allpeds) within the take's reach, with whether each native the
session's `obstacles` command needs succeeded, listed twice: with the camera on the take's first shot and on the
shot of clip frame 1 that looks most the other way (does the list depend on where the camera looks?). Then the
session's own `obstacles` count, as a take records it.

    uv run --project . python -m adapters.rdr2.probes.listing_probe --take <take dir> [--locations out/pool/locations.json]

Prints a line per step (pool size, peds in reach per camera, natives failing, handles gone and new) and writes
report.json under out/probes/rdr2_listing/<stamp>/.
"""
import argparse
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
from adapters.rdr2.adapter import RDR2Adapter  # noqa: E402
from capture import locations  # noqa: E402
from capture import paths as capture_paths  # noqa: E402
from tools import npc_tracks  # noqa: E402

LUA = """
local cx, cy, cz, r = %f, %f, %f, %f
_G.__listing_pool = _G.__listing_pool or native.new('Entity', 2048)
local pool = _G.__listing_pool
local n = native.allpeds(pool)
local mn, mx = native.new('Vector3', 1), native.new('Vector3', 1)
local vr, vf, vu, vp = native.new('Vector3', 1), native.new('Vector3', 1), native.new('Vector3', 1), native.new('Vector3', 1)
local out = { 'total=' .. tostring(n) }
for i = 0, n - 1 do
    local e = pool[i]
    local okp, p = ctx.try('ENTITY', 'GET_ENTITY_COORDS', e, true, true)
    if okp and p and (p.x - cx) ^ 2 + (p.y - cy) ^ 2 + (p.z - cz) ^ 2 <= r * r then
        local okd, vd = ctx.try('ENTITY', '_GET_ENTITY_WORLD_POSITION_OF_DIMENSIONS', e, mn, mx)
        local okm, vm = ctx.try('ENTITY', 'GET_ENTITY_MATRIX', e, vr, vf, vu, vp)
        local _, pl = ctx.try('PED', 'IS_PED_A_PLAYER', e)
        local _, vis = ctx.try('ENTITY', 'IS_ENTITY_VISIBLE', e)
        local _, ex = ctx.try('ENTITY', 'DOES_ENTITY_EXIST', e)
        out[#out + 1] = string.format('%%s|%%.3f %%.3f %%.3f|%%s|%%s|%%s|%%s|%%s', tostring(e), p.x, p.y, p.z,
            tostring(okd), tostring(okm), tostring(pl), tostring(vis), tostring(ex))
    end
end
return out
"""

# --mode repeat: three allpeds calls in one frame, each reduced to the positions in reach (to the centimetre):
# whether one call already differs from the next (duplicates: two handles at one spot; omissions: a spot missing)
LUA_REPEAT = """
local cx, cy, cz, r = %f, %f, %f, %f
_G.__listing_pools = _G.__listing_pools or { native.new('Entity', 2048), native.new('Entity', 2048), native.new('Entity', 2048) }
local out = {}
for c = 1, 3 do
    local pool = _G.__listing_pools[c]
    local n = native.allpeds(pool)
    local spots = {}
    for i = 0, n - 1 do
        local okp, p = ctx.try('ENTITY', 'GET_ENTITY_COORDS', pool[i], true, true)
        if okp and p and (p.x - cx) ^ 2 + (p.y - cy) ^ 2 + (p.z - cz) ^ 2 <= r * r then
            spots[#spots + 1] = string.format('%%.2f,%%.2f,%%.2f', p.x, p.y, p.z)
        end
    end
    out[#out + 1] = tostring(n) .. ';' .. table.concat(spots, ' ')
end
return out
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--take", required=True)
    ap.add_argument("--locations", default=capture_paths.LOCATIONS)
    ap.add_argument("--preroll", type=int, default=45)
    ap.add_argument("--steps", type=int, default=120)
    ap.add_argument("--clock", default="12:00")
    ap.add_argument("--mode", choices=("cameras", "repeat", "settle", "twice"), default="cameras",
                    help="cameras: list with the camera on two shots; repeat: the take's obstacles first, then three "
                         "allpeds calls in one frame compared by position; settle: the take's obstacles right after the step, "
                         "5 and 40 ticks later, with their duplicates (identical centres), against the repeat calls' union")
    ap.add_argument("--label", default="")
    a = ap.parse_args(argv)
    out = os.path.join(capture_paths.OUT, "probes", "rdr2_listing", time.strftime("%Y%m%d_%H%M%S") + ("_" + a.label if a.label else ""))
    os.makedirs(out)
    take = json.load(open(os.path.join(a.take, "take.json"), encoding="utf-8"))
    shots = json.load(open(os.path.join(a.take, "shots.json"), encoding="utf-8"))
    first = shots["steps"][0]["shots"]
    view = first[0]
    away = min(first, key=lambda sh: float(np.dot(sh["fwd"], view["fwd"])))
    centre, _ = npc_tracks.rig_reach(a.take)
    with open(os.path.join(a.take, "npc_tracks.jsonl"), encoding="utf-8") as f:
        reach = float(json.loads(f.readline())["reach_m"])          # what the take listed within (40 m)
    ad = RDR2Adapter()
    for i in range(60):                     # the heartbeat can pause for a few seconds just after the start
        try:
            ad.ensure_ready(restart=False)
            break
        except Exception:                   # noqa: BLE001 -- AdapterError until the loader beats again
            if i == 59:
                raise
            time.sleep(2)
    ad.open()
    report = {"take": a.take, "centre": list(map(float, centre)), "reach_m": reach, "view": view["name"], "away": away["name"], "steps": []}

    def listing():
        with open(os.path.join(getattr(ad, "exchange", None) or ad.sess.exchange, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
            f.write("return function(ctx, native)\n%s\nend\n" % (LUA % (centre[0], centre[1], centre[2], reach)))
        r = ad.sess.cmd("eval", timeout=120)
        lines = [r[k] for k in sorted((k for k in r if k[:1] == "r" and k[1:].isdigit()), key=lambda k: int(k[1:]))]
        total = int(lines[0].split("=")[1])
        peds = {}
        for ln in lines[1:]:
            h, pos, okd, okm, pl, vis, ex = ln.split("|")
            peds[h] = {"pos": [float(v) for v in pos.split()], "dims": okd == "true", "matrix": okm == "true",
                       "player": pl == "true", "visible": vis == "true", "exists": ex == "true"}
        return total, peds

    try:
        loc = locations.get(a.locations, take["location"]["id"])
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(a.clock)
        ad.hide_subject(True)
        ad.begin_frozen(view)
        for _ in range(a.preroll):
            ad.advance(1 / 30)
        prev = None
        if a.mode in ("settle", "twice"):     # twice: three listings in a row with no wait (the first after a step)
            exch = getattr(ad, "exchange", None) or ad.sess.exchange

            def counted(obs):
                humans = [o for o in obs if o["kind"] == "human"]
                spots = [tuple(round(float(v), 2) for v in o["center"]) for o in obs if o["kind"] != "vehicle"]
                return {"humans": len(humans), "peds": len(spots), "unique": len(set(spots)), "spots": set(spots)}
            for k in range(a.steps + 1):
                if k:
                    ad.advance(1 / 30)
                got = {}
                for name, wait in ((("t0", 0), ("t5", 5), ("t45", 40)) if a.mode == "settle" else (("t0", 0), ("t5", 0), ("t45", 0))):
                    if wait:
                        ad.wait_frames(wait)
                    got[name] = counted(ad.obstacles(centre, reach))
                with open(os.path.join(exch, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
                    f.write("return function(ctx, native)\n%s\nend\n" % (LUA_REPEAT % (centre[0], centre[1], centre[2], reach)))
                rr = ad.sess.cmd("eval", timeout=120)
                union = set()
                for key in ("r1", "r2", "r3"):
                    spots = rr[key].partition(";")[2].split()
                    union |= {tuple(round(float(v), 2) for v in sp.split(",")) for sp in spots}
                row = {"step": k, "union": len(union)}
                U = np.array(sorted(union), float).reshape(-1, 3)
                for name, g in got.items():
                    G = np.array(sorted(g["spots"]), float).reshape(-1, 3)   # box centres, not entity origins:
                    miss = int(sum(1 for u in U if not len(G) or np.min(np.linalg.norm(G[:, :2] - u[:2], axis=1)) > 0.6))
                    row[name] = {"peds": g["peds"], "unique": g["unique"], "missing": miss}   # nearest within 0.6 m
                report["steps"].append(row)
                print("step %3d: union %d; %s" % (k, len(union), "; ".join("%s peds %d unique %d missing %d" % (
                    n, row[n]["peds"], row[n]["unique"], row[n]["missing"]) for n in ("t0", "t5", "t45"))), flush=True)
            return 0
        if a.mode == "repeat":
            exch = getattr(ad, "exchange", None) or ad.sess.exchange
            for k in range(a.steps + 1):
                if k:
                    ad.advance(1 / 30)
                obs = ad.obstacles(centre, reach)
                with open(os.path.join(exch, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
                    f.write("return function(ctx, native)\n%s\nend\n" % (LUA_REPEAT % (centre[0], centre[1], centre[2], reach)))
                rr = ad.sess.cmd("eval", timeout=120)
                calls = []
                for key in ("r1", "r2", "r3"):
                    n, _, spots = rr[key].partition(";")
                    sp = spots.split() if spots else []
                    calls.append({"pool": int(n), "in_reach": len(sp), "unique": len(set(sp)), "spots": sorted(set(sp))})
                union = set().union(*(set(c["spots"]) for c in calls))
                row = {"step": k, "obstacles": len(obs), "humans_listed": sum(o["kind"] == "human" for o in obs),
                       "calls": [{x: c[x] for x in ("pool", "in_reach", "unique")} for c in calls], "union": len(union),
                       "missing_per_call": [len(union - set(c["spots"])) for c in calls]}
                report["steps"].append(row)
                print("step %3d: obstacles %d (humans %d); calls pool/in reach/unique %s; union %d; missing per call %s" % (
                    k, len(obs), row["humans_listed"], " ".join("%d/%d/%d" % (c["pool"], c["in_reach"], c["unique"]) for c in calls),
                    len(union), row["missing_per_call"]), flush=True)
            return 0
        for k in range(a.steps + 1):
            if k:
                ad.advance(1 / 30)
            ad.set_camera(view)
            ad.wait_frames(int(ad.settings["settle"]))
            total, peds = listing()
            obs = ad.obstacles(centre, reach)
            ad.set_camera(away)
            ad.wait_frames(int(ad.settings["settle"]))
            total_a, peds_a = listing()
            ad.set_camera(view)
            fails = sorted(h for h, p in peds.items() if not (p["dims"] and p["matrix"]))
            gone = sorted(set(prev) - set(peds)) if prev is not None else []
            new = sorted(set(peds) - set(prev)) if prev is not None else []
            row = {"step": k, "pool": total, "in_reach": len(peds), "humans_listed": sum(o["kind"] == "human" for o in obs),
                   "obstacles": len(obs), "pool_away": total_a, "in_reach_away": len(peds_a),
                   "only_view": sorted(set(peds) - set(peds_a)), "only_away": sorted(set(peds_a) - set(peds)),
                   "natives_failed": fails, "gone": [[h, prev[h]["pos"]] for h in gone], "new": [[h, peds[h]["pos"]] for h in new],
                   "invisible": sorted(h for h, p in peds.items() if not p["visible"])}
            report["steps"].append(row)
            print("step %3d: pool %d, in reach %d (away %d), obstacles %d; natives failed %d; gone %d, new %d; only in view %d, "
                  "only away %d" % (k, total, len(peds), len(peds_a), len(obs), len(fails), len(gone), len(new),
                                     len(row["only_view"]), len(row["only_away"])), flush=True)
            prev = peds
    finally:
        with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
        try:
            ad.end_frozen()
        finally:
            ad.close()
    print("wrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
