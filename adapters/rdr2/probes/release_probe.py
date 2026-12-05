"""Do the people, animals and vehicles the session's `keep` made its own go back to the game at `keep
release` (capture pool, factory lane wagons, 2026-12-05: a retake's keep 41 s after the first attempt's
release found 33 entities script-owned already, against 5 at the first attempt)?

At a take's location, as a take is: go_to, the clock, the player hidden, begin_frozen on the take's first
shot (density 0 and keep, the adapter's default population hold), --steps time steps, then end_frozen
(keep release, density 1, unfreeze). Around the rig (--radius m) the entities listed with
IS_ENTITY_A_MISSION_ENTITY before the hold, while held and after the release (at once, after --waits
seconds of the world running); of those the keep took, how many still read as mission entities and how
many are gone. Then the ways to give back those still held are tried, half each: (A) the session's own
again (SET_ENTITY_AS_MISSION_ENTITY true true) and SET_ENTITY_AS_NO_LONGER_NEEDED, (B)
SET_PED_AS_NO_LONGER_NEEDED / SET_VEHICLE_AS_NO_LONGER_NEEDED on typed handles; and the census again.
Last, a second begin_frozen as a retake's: what its keep reports owned.

    uv run --project . python -m adapters.rdr2.probes.release_probe --take <take dir> [--steps 30] [--waits 0,10,41]

Writes report.json under out/probes/rdr2_release/<stamp>/.

Factory lane, 2026-12-05 (instance 50, a freshly started game, 30 steps): before the hold 66 listed within
150 m, 5 mission entities; the keep took 66 and found 29 owned already (nothing had been kept in this game
before: the game's own scripts' people, taken up after the teleport); held 99 mission of 112; released: 30
at once (the release gave back 69), 33 at +10 s, 6 at +41 s (of the held ones still mission 25, 25, 1: the
scripts' own, gone or given back as the world runs); a second keep then owned 4. No leak: the pool's
owned 33 at a retake was the game's scripts after its teleport. (B's typed handles: RedLua knows no
'Ped'/'Vehicle' type here, "unknown method".)
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
from adapters.rdr2.adapter import RDR2Adapter  # noqa: E402
from capture import locations  # noqa: E402
from capture import paths as capture_paths  # noqa: E402

CENSUS = r"""
local R2 = RADIUS ^ 2
local P = _G.__release_probe or { objs = {} }
_G.__release_probe = P
local pool = native.new('Entity', 2048)
local all, mission = {}, {}
for _, kind in ipairs({ 'peds', 'vehicles' }) do
	local count = kind == 'peds' and native.allpeds(pool) or native.allvehicles(pool)
	for i = 0, count - 1 do
		local ok, e
		if kind == 'peds' then
			ok, e = ctx.try('ENTITY', 'GET_PED_INDEX_FROM_ENTITY_INDEX', pool[i])
		else
			ok, e = ctx.try('ENTITY', 'GET_VEHICLE_INDEX_FROM_ENTITY_INDEX', pool[i])
		end
		if ok and e and not (kind == 'peds' and select(2, ctx.try('PED', 'IS_PED_A_PLAYER', e))) then
			local okp, q = ctx.try('ENTITY', 'GET_ENTITY_COORDS', e, true, true)
			if okp and q and (q.x - X) ^ 2 + (q.y - Y) ^ 2 + (q.z - Z) ^ 2 <= R2 then
				local key = (kind == 'peds' and 'p' or 'v') .. tostring(e)
				P.objs[key] = e
				all[#all + 1] = key
				if select(2, ctx.try('ENTITY', 'IS_ENTITY_A_MISSION_ENTITY', e)) then
					mission[#mission + 1] = key
				end
			end
		end
	end
end
return { table.concat(all, ','), table.concat(mission, ',') }
"""

GIVE_BACK = r"""
local P = _G.__release_probe
local done, errs = 0, {}
for key in string.gmatch(KEYS, '[^,]+') do
	local e = P.objs[key]
	if e then
		local ok, err
		if METHOD == 'A' then
			ctx.try('ENTITY', 'SET_ENTITY_AS_MISSION_ENTITY', e, true, true)
			local ref = native.new('Entity', 1)
			ref[0] = e
			ok, err = pcall(native.call, 'ENTITY', 'SET_ENTITY_AS_NO_LONGER_NEEDED', ref)
		elseif key:sub(1, 1) == 'p' then
			local ref = native.new('Ped', 1)
			ref[0] = e
			ok, err = pcall(native.call, 'PED', 'SET_PED_AS_NO_LONGER_NEEDED', ref)
		else
			local ref = native.new('Vehicle', 1)
			ref[0] = e
			ok, err = pcall(native.call, 'VEHICLE', 'SET_VEHICLE_AS_NO_LONGER_NEEDED', ref)
		end
		if ok then
			done = done + 1
		elseif #errs < 3 then
			errs[#errs + 1] = tostring(err)
		end
	end
end
return { done, table.concat(errs, ' | ') }
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--take", required=True)
    ap.add_argument("--locations", default=capture_paths.LOCATIONS)
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--waits", default="0,10,41", help="seconds after the release (cumulative points) to list again")
    ap.add_argument("--radius", type=float, default=150.0)
    ap.add_argument("--clock", default="12:00")
    a = ap.parse_args(argv)
    out = os.path.join(capture_paths.OUT, "probes", "rdr2_release", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out)
    take = json.load(open(os.path.join(a.take, "take.json"), encoding="utf-8"))
    shots = json.load(open(os.path.join(a.take, "shots.json"), encoding="utf-8"))
    view = shots["steps"][0]["shots"][0]
    ad = RDR2Adapter()
    for i in range(60):
        try:
            ad.ensure_ready(restart=False)
            break
        except Exception:                   # noqa: BLE001 -- AdapterError until the loader beats again
            if i == 59:
                raise
            time.sleep(2)
    ad.open()
    rep = {"take": a.take, "radius_m": a.radius, "steps": a.steps}
    loc = locations.get(a.locations, take["location"]["id"])
    x, y, z = (float(v) for v in view["pos"][:3])

    def lua(body, **subs):
        head = "local X, Y, Z, RADIUS = %.3f, %.3f, %.3f, %.1f\n" % (x, y, z, a.radius)
        for k, v in subs.items():
            head += "local %s = %s\n" % (k, json.dumps(v))
        with open(os.path.join(ad.sess.exchange, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
            f.write("return function(ctx, native)\n%s%s\nend\n" % (head, body))
        r = ad.sess.cmd("eval", timeout=600)
        return [r.get("r%d" % i, "") for i in range(1, 3)]

    def census(label, kept=None):
        alls, miss = (set(v for v in s.split(",") if v) for s in lua(CENSUS))
        row = {"label": label, "listed": len(alls), "mission": len(miss)}
        if kept is not None:
            row.update({"kept_still_mission": len(kept & miss), "kept_listed_not_mission": len((kept & alls) - miss),
                        "kept_gone": len(kept - alls)})
        print("%-22s %s" % (label, {k: v for k, v in row.items() if k != "label"}), flush=True)
        rep.setdefault("census", []).append(row)
        return alls, miss

    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(a.clock)
        ad.hide_subject(True)
        _, m0 = census("before the hold")
        ad.begin_frozen(view)
        rep["keep"] = {k: ad.kept.get(k) for k in ("kept_people", "kept_animals", "kept_vehicles", "owned", "walking", "wandering", "kept_total")}
        print("keep: %s" % rep["keep"], flush=True)
        try:
            for _ in range(a.steps):
                ad.advance(1 / 30)
            _, m1 = census("held")
        finally:
            ad.end_frozen()
        kept = m1 - m0
        rep["kept_seen"] = len(kept)
        t0, last = time.time(), None
        for w in [float(v) for v in a.waits.split(",")]:
            time.sleep(max(0.0, t0 + w - time.time()))
            last = census("released +%.0f s" % w, kept)
        still = sorted(kept & last[1])
        half = len(still) // 2
        for method, keys in (("A", still[:half]), ("B", still[half:])):
            done, errs = lua(GIVE_BACK, METHOD=method, KEYS=",".join(keys))
            rep.setdefault("give_back", []).append({"method": method, "tried": len(keys), "calls_ok": done, "errors": errs})
            print("give back %s: %d tried, %s calls ok %s" % (method, len(keys), done, errs), flush=True)
        ad.sess.cmd("wait", 60)
        alls, miss = (set(v for v in s.split(",") if v) for s in lua(CENSUS))
        for method, keys in (("A", set(still[:half])), ("B", set(still[half:]))):
            row = {"method": method, "still_mission": len(keys & miss), "gone": len(keys - alls)}
            rep.setdefault("after_give_back", []).append(row)
            print("after give back %s: %s" % (method, row), flush=True)
        ad.begin_frozen(view)
        rep["second_keep"] = {k: ad.kept.get(k) for k in ("kept_people", "kept_animals", "kept_vehicles", "owned", "kept_total")}
        print("second keep: %s" % rep["second_keep"], flush=True)
        ad.end_frozen()
    finally:
        with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1)
        ad.close()
    print("report: %s" % os.path.join(out, "report.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
