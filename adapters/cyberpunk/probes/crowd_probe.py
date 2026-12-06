"""Do people appear and vanish in a held world, and what stops it? (QC round 14, cyberpunk-037/082: at the Cherry
Blossom Market people at the head of the stairs, and at Kabuki on the far steps, drawn in some clip frames and not
in others; the listing shows them spawned and despawned where they stand.)

At a take's location, as the take loop does it (the take's cameras prepared, the subject hidden and the world held,
the census, begin_frozen), then the actions in --actions, one after another:
  step            one 1/30 s step (at the metered view, as the take loop's steps after a shot)
  hold<N>         N frames with the world held (a take holds the world about 25 s a camera)
  cams<N>         the next clip frame's cameras set one after another, each held N frames
  shot            the camera at --shot, one capture (a JPEG crop of --crop is kept)
  opt:Cat/Key=v   an engine option set for the rest of the run (GameOptions; the session gives it back at its end)
  census          the parked player to eight sides and back (census_m)
After every step every character within --radius m of the rig centre is tracked by its entity id (the session's
queries plus what was tracked before, alive while the entity is attached): the report counts the ones that appear
(a new id), vanish (detached or gone) and jump (moved over 1 m in one step: a pooled crowd entity reused) per step, with where and how far from the parked player in z.

    uv run --project . python -m adapters.cyberpunk.probes.crowd_probe <take dir> --label base
        [--actions step,step,...] [--repeat N] [--radius 50] [--set key=json ...] [--shot NAME --crop x,y,w,h]

Writes out/probes/cyberpunk_crowd/<location>/<label>.json (and crops <label>_<n>.jpg).
"""
import argparse
import json
import os
import sys
import time

from PIL import Image

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter

TRACK = r"""
local cx, cy, cz, r = %f, %f, %f, %f
E.crowd = E.crowd or {}
local T = E.crowd
local player = Game.GetPlayer()
local pp = player:GetWorldPosition()
local function key(e) return tostring(e:GetEntityID().hash) end
local found = {}
for _, e in ipairs(player:GetEntitiesAroundObject(r + 40)) do found[#found + 1] = e end
local q = TSQ_NPC(); q.maxDistance = r + 40; q.testedSet = TargetingSet.Complete
local _, parts = Game.GetTargetingSystem():GetTargetParts(player, q)
for _, part in ipairs(parts or {}) do
  local ok, e = pcall(function() return TS_TargetPartInfo.GetComponent(part):GetEntity() end)
  if ok and e then found[#found + 1] = e end
end
local seen = {}
for _, e in ipairs(found) do
  local okn, npc = pcall(function() return e:IsNPC() end)
  if okn and npc then
    local k = key(e)
    if not seen[k] then
      seen[k] = true
      local p = e:GetWorldPosition()
      if (p.x - cx) ^ 2 + (p.y - cy) ^ 2 + (p.z - cz) ^ 2 <= r * r then
        if not T[k] then
          local crowd = select(2, pcall(function() return e:IsCrowd() end))
          T[k] = { e = e, new = true, crowd = tostring(crowd) }
        end
      end
    end
  end
end
local n = 0
for k, t in pairs(T) do
  local e = t.e
  local alive = IsDefined(e) and select(2, pcall(function() return e:IsAttached() end)) ~= false
  if alive then
    local p = e:GetWorldPosition()
    if t.p and ((p.x - t.p.x) ^ 2 + (p.y - t.p.y) ^ 2 + (p.z - t.p.z) ^ 2) > 1.0 then
      out(string.format('jump|%%s|%%.2f %%.2f %%.2f|%%.2f|%%s', k, p.x, p.y, p.z, p.z - pp.z, t.crowd))
    end
    t.p = p
    n = n + 1
    if t.new then
      out(string.format('appear|%%s|%%.2f %%.2f %%.2f|%%.2f|%%s', k, p.x, p.y, p.z, p.z - pp.z, t.crowd))
      t.new = false
    end
  else
    local p = t.p or { x = 0, y = 0, z = 0 }
    out(string.format('vanish|%%s|%%.2f %%.2f %%.2f|%%.2f|%%s', k, p.x, p.y, p.z, p.z - pp.z, t.crowd))
    T[k] = nil
  end
end
out('alive|' .. n .. '|' .. string.format('%%.2f', pp.z))
"""


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--label", default="base")
    ap.add_argument("--actions", default="step")
    ap.add_argument("--repeat", type=int, default=10)
    ap.add_argument("--radius", type=float, default=50.0)
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--shot", default=None)
    ap.add_argument("--crop", default="0,0,1,1")
    ap.add_argument("--keep", action="store_true", help="leave the adapter session open (do not show the subject)")
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    centre = shots["placement"]["rig_center_world"]
    by = {s["name"]: s for st in shots["steps"] for s in st["shots"]}
    first = shots["steps"][0]["shots"][0]
    over = {k: json.loads(v) for k, v in (kv.split("=", 1) for kv in a.set)}
    ad = CyberpunkAdapter(over)
    ad.ensure_ready(restart=False)
    ad.open()
    loc = tk["location"]
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_crowd", loc["id"])
    os.makedirs(out, exist_ok=True)
    crop = [float(v) for v in a.crop.split(",")]
    rows = []
    t0 = time.time()

    def track(label):
        txt = ad.eval(TRACK % (centre[0], centre[1], centre[2], a.radius))
        ev = {"appear": [], "vanish": [], "jump": []}
        alive = None
        for line in txt.splitlines():
            f = line.split("|")
            if f[0] in ev:
                ev[f[0]].append({"id": f[1], "pos": [float(v) for v in f[2].split()], "dz": float(f[3]), "crowd": f[4]})
            elif f[0] == "alive":
                alive, pz = int(f[1]), float(f[2])
            elif line.startswith("ERROR"):
                print(line)
        row = {"after": label, "t": round(time.time() - t0, 1), "alive": alive,
               "appear": len(ev["appear"]), "vanish": len(ev["vanish"]), "jump": len(ev["jump"]), "events": ev}
        rows.append(row)
        print(json.dumps({k: row[k] for k in ("after", "t", "alive", "appear", "vanish", "jump")}),
              " ".join("%s(%.1f,%.1f,%.1f dz%.1f)" % (k[0], *e["pos"], e["dz"]) for k in ev for e in ev[k])[:600], flush=True)

    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        ad.begin_frozen(first)
        track("held")
        track("held")
        n = 0
        for rep in range(a.repeat):
            for act in a.actions.split(","):
                if act == "step":
                    ad.advance(1 / 30.0)
                    track("step%d" % rep)
                elif act.startswith("cams"):
                    # the clip frame's cameras in the take's order, each held N frames (as its shots are)
                    # (prepare_take has put them in the take's order)
                    for sh in shots["steps"][min(rep + 1, len(shots["steps"]) - 1)]["shots"]:
                        ad.set_camera(sh)
                        ad.wait_frames(int(act[4:]))
                elif act.startswith("hold"):
                    ad.wait_frames(int(act[4:]))
                elif act == "census":
                    ad.sess.cmd("census", "%.1f" % float(ad.settings["census_m"]), timeout=60)
                    ad._park()
                    track("census")
                elif act.startswith("opt:") and rep == 0:
                    path, _, v = act[4:].partition("=")
                    cat, k = path.rsplit("/", 1)
                    got = ad.sess.cmd("option", "set %s %s %s" % (cat, k, v)).get("option")
                    print("option", cat, k, v, "->", got)
                elif act == "shot":
                    sh = by[a.shot] if a.shot else first
                    ad.set_camera(sh)
                    p = os.path.join(out, "%s_%02d.bmp" % (a.label, n))
                    ad.capture(p, None)
                    im = Image.open(p)
                    W, H = im.size
                    im.crop((int(crop[0] * W), int(crop[1] * H), int((crop[0] + crop[2]) * W),
                             int((crop[1] + crop[3]) * H))).convert("RGB").save(p[:-4] + ".jpg", quality=90)
                    os.remove(p)
                    n += 1
    finally:
        if not a.keep:
            ad.close()
    tot = {k: sum(r[k] for r in rows[2:]) for k in ("appear", "vanish", "jump")}
    print("total", json.dumps(tot))
    with open(os.path.join(out, a.label + ".json"), "w") as f:
        json.dump({"take": a.take, "actions": a.actions, "repeat": a.repeat, "set": over, "total": tot, "rows": rows}, f, indent=1)


if __name__ == "__main__":
    main(sys.argv[1:])
