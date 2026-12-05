"""Which call pattern corrupts LuaJIT's heap in GTA V Enhanced's RedLua (lua51.dll+0x5C83, +0x5DDE,
+0x5DE2: all inside one function of lua51.dll's allocator, 0x5A80-0x6063, unlinking a free chunk;
the same lua51.dll as RDR2's, where it never faulted; the capture pool, 2026-12-05: about a minute into
a session, at the collector's first cycle; probes/redlua_fault_probe.py: a session's garbage collected
after the collector was stopped faulted within 30 s)?

In one session, each test runs its call pattern --n times (yielding a frame every 200), then collects
the garbage three times (collectgarbage 'collect') and asks the session for its state: a test whose
garbage faults the allocator leaves the session without an answer and the loader's heartbeat stopped;
the game is then started again for the next test. Tests:
  control  plain Lua garbage: tables and strings;
  coords   GET_ENTITY_COORDS of the player (a Vector3 returned by value);
  float    a new float buffer per call, GET_GROUND_Z_FOR_3D_COORD;
  vector   a new Vector3 buffer per call, GET_SAFE_COORD_FOR_PED;
  matrix   new Vector3 buffers per call, GET_ENTITY_MATRIX and GET_MODEL_DIMENSIONS of the player;
  pool     a new Entity array of 2048 per call, native.allpeds and every element's GET_ENTITY_COORDS;
  slots    one Entity array, native.allpeds and its elements (slot objects) kept in a table each call;
  handles  the same, each element's own handle object (GET_PED_INDEX_FROM_ENTITY_INDEX) kept instead;
  create   CREATE_RANDOM_PED beside the player, made the script's own and deleted (DELETE_PED);
  crowd    the session's crowd of 12 and walk, then the session ended (releasing them) and opened again;
  teleport the session's teleport across the map and back (900 frames of streaming each way);
  sessions the session ended and opened again, then a wait of 600 frames;
  keepcycle at --at: the session's keep of everyone within 150 m, then the session ended (its end gives
           them back: SET_ENTITY_AS_NO_LONGER_NEEDED) and opened again;
  crowdcycle at --at: the session's crowd of 12 and walk, the session ended and opened again;
  mission  at --at, by eval: everyone within 150 m made the script's own and given back, 5 times.

    CAPTURE_INSTANCE=50 CAPTURE_DISPLAY=:102 uv run --project . python -m adapters.gtav.probes.redlua_heap_probe \
        [--tests control,coords,float,vector,matrix,pool,slots,handles,create,crowd,teleport,sessions] [--n 20000] [--rounds 4]

Writes report.json under out/probes/gtave_redlua_heap/<stamp>/.

Instance 50 on 209-107, 2026-12-05, nothing faulted: control, coords, float, vector, matrix (20,000 calls
each), pool and slots (400 whole pools, about 20 people each), handles (400), create (100 people made and
deleted), crowd (4 sessions, nobody placed at the save's spot), teleport (4 trips across the map and
back), sessions (4, 600 frames each); at Vinewood corner: mission (3 sessions of 5 rounds, 938 people and
vehicles made the script's own and given back), keepcycle (3 sessions, 120-157 kept and given back at the
session's end), crowdcycle (3 sessions, 6-7 walkers). Every test's garbage collected three times and a
new session opened: each part alone leaves the heap whole (redlua_fault_probe.py: a whole take start
does not).
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
from adapters.common import redlua  # noqa: E402
from adapters.gtav import launch  # noqa: E402
from adapters.gtav.adapter import GTAVEnhancedAdapter  # noqa: E402
from capture import paths as capture_paths  # noqa: E402

HEAD = r"""
local ped = select(2, ctx.try('PLAYER', 'PLAYER_PED_ID'))
local p0 = select(2, ctx.try('ENTITY', 'GET_ENTITY_COORDS', ped, true))
local X, Y, Z = p0.x, p0.y, p0.z
local done = 0
local keep = {}
"""

BODIES = {
    "control": "local t = { i, tostring(i) .. 'x', { i } }",
    "coords": "local ok, p = ctx.try('ENTITY', 'GET_ENTITY_COORDS', ped, true)",
    "float": "local gz = native.new('float', 1) ctx.try('MISC', 'GET_GROUND_Z_FOR_3D_COORD', X, Y, Z + 2.0, gz, false, false)",
    "vector": "local v = native.new('Vector3', 1) ctx.try('PATHFIND', 'GET_SAFE_COORD_FOR_PED', X + (i % 7), Y, Z, true, v, 8)",
    "matrix": ("local a, b, c, d = native.new('Vector3', 1), native.new('Vector3', 1), native.new('Vector3', 1), native.new('Vector3', 1) "
               "ctx.try('ENTITY', 'GET_ENTITY_MATRIX', ped, a, b, c, d) "
               "local mn, mx = native.new('Vector3', 1), native.new('Vector3', 1) "
               "local okh, m = ctx.try('ENTITY', 'GET_ENTITY_MODEL', ped) "
               "ctx.try('MISC', 'GET_MODEL_DIMENSIONS', m, mn, mx)"),
    "pool": ("local pool = native.new('Entity', 2048) local n = native.allpeds(pool) "
             "for j = 0, n - 1 do local ok, p = ctx.try('ENTITY', 'GET_ENTITY_COORDS', pool[j], true) end"),
    "slots": ("P_SLOTS = P_SLOTS or native.new('Entity', 2048) local n = native.allpeds(P_SLOTS) "
              "local s = {} for j = 0, n - 1 do s[#s + 1] = P_SLOTS[j] end keep[i % 50] = s"),
}
BODIES.update({
    "handles": ("P_SLOTS = P_SLOTS or native.new('Entity', 2048) local n = native.allpeds(P_SLOTS) "
                "local s = {} for j = 0, n - 1 do local ok, h = ctx.try('ENTITY', 'GET_PED_INDEX_FROM_ENTITY_INDEX', P_SLOTS[j]) "
                "s[#s + 1] = h end keep[i % 50] = s"),
    "create": ("local ok, p = ctx.try('PED', 'CREATE_RANDOM_PED', X + 3.0, Y + 3.0, Z) "
               "if ok and p and p ~= 0 then ctx.try('ENTITY', 'SET_ENTITY_AS_MISSION_ENTITY', p, true, true) "
               "local r = native.new('Ped', 1) r[0] = p pcall(native.call, 'PED', 'DELETE_PED', r) end"),
})
PER = {"pool": 50, "slots": 50, "handles": 50, "create": 200}   # whole pools or new people per call: fewer calls
# session commands rather than eval: the crowd (12 walkers placed, then the session ended, which
# releases them), a teleport across the map and back, and sessions ended and opened again
COMMANDS = ("crowd", "teleport", "sessions", "keepcycle", "crowdcycle", "mission")
MISSION = r"""
local R2 = 150 ^ 2
local pool = native.new('Entity', 2048)
local made, freed = 0, 0
for round = 1, ROUNDS do
	local got = {}
	for _, kind in ipairs({ 'peds', 'vehicles' }) do
		local n = kind == 'peds' and native.allpeds(pool) or native.allvehicles(pool)
		for j = 0, n - 1 do
			local idx = kind == 'peds' and 'GET_PED_INDEX_FROM_ENTITY_INDEX' or 'GET_VEHICLE_INDEX_FROM_ENTITY_INDEX'
			local ok, v = ctx.try('ENTITY', idx, pool[j])
			local okp, q = ctx.try('ENTITY', 'GET_ENTITY_COORDS', pool[j], true)
			if ok and v and okp and q and v ~= ped and (q.x - X) ^ 2 + (q.y - Y) ^ 2 + (q.z - Z) ^ 2 <= R2
				and not select(2, ctx.try('ENTITY', 'IS_ENTITY_A_MISSION_ENTITY', v)) then
				if ctx.try('ENTITY', 'SET_ENTITY_AS_MISSION_ENTITY', v, true, true) then
					got[#got + 1] = v
					made = made + 1
				end
			end
		end
	end
	ctx.wait(30)
	for _, v in ipairs(got) do
		local ref = native.new('Entity', 1)
		ref[0] = v
		if pcall(native.call, 'ENTITY', 'SET_ENTITY_AS_NO_LONGER_NEEDED', ref) then freed = freed + 1 end
	end
	ctx.wait(30)
end
return { made, freed }
"""


def collect(ad):
    with open(os.path.join(ad.sess.exchange, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
        f.write("return function(ctx, native)\nfor _ = 1, 3 do collectgarbage('collect') ctx.wait(1) end\n"
                "return collectgarbage('count')\nend\n")
    return round(float(ad.sess.cmd("eval", timeout=120).get("r1", 0)), 1)


def command_test(ad, test, a):
    """The session's own commands, each followed by full collections and a wait for a late fault."""
    out = {}
    x, y, z = (float(v) for v in ad.sess.cmd("state")["player"].split()[:3])
    if test == "crowd":
        for k in range(a.rounds):
            r = ad.sess.cmd("crowd", "12 %.3f %.3f %.3f 10" % (x, y, z), timeout=120)
            ad.sess.cmd("walk")
            ad.sess.cmd("wait", 120)
            ad.close()                          # the session's end releases its walkers
            ad.open()
            out.setdefault("placed", []).append(int(r.get("crowd") or 0))
            out.setdefault("kb_after_collect", []).append(collect(ad))
            time.sleep(10)
    elif test == "teleport":
        far = [(-1037.0, -2737.0, 13.8), (1700.0, 3300.0, 41.0), (-150.0, 6400.0, 31.0)]
        for k in range(a.rounds):
            fx, fy, fz = far[k % len(far)]
            ad.sess.cmd("teleport", "%.3f %.3f %.3f 0 900 1" % (fx, fy, fz), timeout=180)
            ad.sess.cmd("wait", 300)
            ad.sess.cmd("teleport", "%.3f %.3f %.3f 0 900 1" % (x, y, z), timeout=180)
            out.setdefault("kb_after_collect", []).append(collect(ad))
            time.sleep(10)
    elif test in ("keepcycle", "crowdcycle", "mission"):
        if a.at:
            ax, ay, az = (float(v) for v in a.at.split(","))
            if (ax - x) ** 2 + (ay - y) ** 2 > 400:
                ad.sess.cmd("teleport", "%.3f %.3f %.3f 0 900 1" % (ax, ay, az), timeout=180)
                ad.sess.cmd("wait", 900)       # the population streams in
            x, y, z = ax, ay, az
        for k in range(a.rounds):
            if test == "keepcycle":
                r = ad.sess.cmd("keep", "%.3f %.3f %.3f 150" % (x, y, z), timeout=120)
                out.setdefault("kept", []).append(int(r.get("kept") or 0))
                ad.sess.cmd("wait", 120)
            elif test == "crowdcycle":
                r = ad.sess.cmd("crowd", "12 %.3f %.3f %.3f 10" % (x, y, z), timeout=120)
                ad.sess.cmd("walk")
                out.setdefault("placed", []).append(int(r.get("crowd") or 0))
                ad.sess.cmd("wait", 120)
            else:
                with open(os.path.join(ad.sess.exchange, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
                    f.write("return function(ctx, native)\n%s\nlocal ROUNDS = 5\n%s\nend\n" % (HEAD, MISSION))
                r = ad.sess.cmd("eval", timeout=600)
                out.setdefault("made_freed", []).append([r.get("r1"), r.get("r2")])
            ad.close()                          # the session's end gives back what keep or crowd made its own
            ad.open()
            out.setdefault("kb_after_collect", []).append(collect(ad))
            time.sleep(10)
            ad.sess.cmd("state")
    elif test == "sessions":
        for k in range(a.rounds):
            ad.close()
            ad.open()
            ad.sess.cmd("state")
            ad.sess.cmd("wait", 600)            # about the minute after which the pool's faults came
            out.setdefault("kb_after_collect", []).append(collect(ad))
            time.sleep(10)
    out["rounds"] = a.rounds
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tests", default="control,coords,float,vector,matrix,pool,slots")
    ap.add_argument("--n", type=int, default=20000)
    ap.add_argument("--rounds", type=int, default=4, help="rounds of the command tests (crowd, teleport, sessions)")
    ap.add_argument("--at", help="x,y,z: keepcycle, crowdcycle and mission run there (a busy street)")
    a = ap.parse_args(argv)
    out = os.path.join(capture_paths.OUT, "probes", "gtave_redlua_heap", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out)
    rep = {"n": a.n, "tests": []}
    ad = None
    for test in a.tests.split(","):
        n = max(1, a.n // PER.get(test, 1))
        row = {"test": test, "calls": n}
        try:
            if ad is None:
                ad = GTAVEnhancedAdapter()
                t0 = time.time()
                ad.ensure_ready(restart=True)
                row["start_s"] = round(time.time() - t0, 1)
                ad.open()
            if test in COMMANDS:
                row.update(command_test(ad, test, a))
                ad.sess.cmd("state")
                row["faulted"] = redlua.heartbeat_age(ad.exchange) > 10
                print("%-8s %s" % (test, {k: v for k, v in row.items() if k != "test"}), flush=True)
                rep["tests"].append(row)
                with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
                    json.dump(rep, f, indent=1)
                continue
            body = ("return function(ctx, native)\n%s\nfor i = 1, %d do\n%s\ndone = done + 1\n"
                    "if i %% 200 == 0 then ctx.wait(1) end\nend\n"
                    "local kb = collectgarbage('count')\nkeep = nil\n"
                    "for _ = 1, 3 do collectgarbage('collect') ctx.wait(1) end\n"
                    "return { done, kb, collectgarbage('count') }\nend\n") % (HEAD, n, BODIES[test])
            with open(os.path.join(ad.sess.exchange, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
                f.write(body)
            t0 = time.time()
            r = ad.sess.cmd("eval", timeout=900)
            row.update({"done": int(float(r.get("r1", 0))), "kb_before_collect": round(float(r.get("r2", 0)), 1),
                        "kb_after_collect": round(float(r.get("r3", 0)), 1), "s": round(time.time() - t0, 1)})
            time.sleep(10)                      # a fault in a finaliser may come a moment later
            ad.sess.cmd("wait", 60)
            ad.sess.cmd("state")
            row["faulted"] = redlua.heartbeat_age(ad.exchange) > 10
        except Exception as e:                  # noqa: BLE001 -- a fault shows as a command timing out
            row.update({"faulted": True, "error": str(e)[:300], "heartbeat_age_s": round(redlua.heartbeat_age(ad.exchange), 1) if ad else None})
            try:
                launch.close_game(print, launch.ENHANCED)
            except Exception as e2:             # noqa: BLE001
                row["close_error"] = str(e2)[:200]
            ad = None
        print("%-8s %s" % (test, {k: v for k, v in row.items() if k != "test"}), flush=True)
        rep["tests"].append(row)
        with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1)
    if ad is not None:
        try:
            ad.close()
        except Exception:                       # noqa: BLE001
            pass
    try:
        launch.close_game(print, launch.ENHANCED)
    except Exception:                           # noqa: BLE001
        pass
    print("report: %s" % os.path.join(out, "report.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
