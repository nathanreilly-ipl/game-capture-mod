"""Who stands near a location: every character within a radius of it with its record, appearance and
distance (QC round 12, cyberpunk-084/085: a smoker at Badlands drawn as one glossy red-orange body
with a magenta smoke puff; is she a chrome-bodied character the game spawns, and is it always her).

    uv run --project . python -m adapters.cyberpunk.probes.npc_look_probe --location <id> [--radius 15]
        [--repeat 3]  (teleport away and back between repeats: does the same character come back)

Prints one line per character and writes out/probes/cyberpunk_npc_look/<location>.json.
"""
import argparse
import json
import os
import sys

from capture import locations as capture_locations
from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter
from . import repl

LUA = r"""
local cx, cy, cz, r = %f, %f, %f, %f
local player = Game.GetPlayer()
local pp = player:GetWorldPosition()
local reach = r + math.sqrt((pp.x - cx) ^ 2 + (pp.y - cy) ^ 2 + (pp.z - cz) ^ 2)
local seen = {}
local list = player:GetEntitiesAroundObject(reach)
for _, e in ipairs(list) do
  local ok, npc = pcall(function() return e:IsNPC() end)
  if ok and npc then
    local p = e:GetWorldPosition()
    local d = math.sqrt((p.x - cx) ^ 2 + (p.y - cy) ^ 2 + (p.z - cz) ^ 2)
    if d <= r then
      local id = tostring(e:GetEntityID().hash)
      if not seen[id] then
        seen[id] = true
        local app = select(2, pcall(function() return NameToString(e:GetCurrentAppearanceName()) end))
        local rec = select(2, pcall(function() return TDBID.ToStringDEBUG(e:GetRecordID()) end))
        local crowd = select(2, pcall(function() return e:IsCrowd() end))
        local quest = select(2, pcall(function() return e:IsQuest() end))
        out(string.format('npc|%%s|%%.2f|%%.3f %%.3f %%.3f|%%s|%%s|crowd=%%s|quest=%%s', id, d, p.x, p.y, p.z,
          tostring(rec), tostring(app), tostring(crowd), tostring(quest)))
      end
    end
  end
end
"""


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", required=True)
    ap.add_argument("--radius", type=float, default=15.0)
    ap.add_argument("--repeat", type=int, default=1)
    a = ap.parse_args(argv)
    loc = capture_locations.get(capture_paths.LOCATIONS, a.location)
    ad = CyberpunkAdapter({})
    ad.ensure_ready(restart=False)
    ad.open()
    rounds = []
    try:
        for i in range(a.repeat):
            if i:
                x, y, z = loc["position"]
                ad.go_to([x + 400.0, y + 400.0, z], loc["facing_deg"])
            ad.go_to(loc["position"], loc["facing_deg"])
            x, y, z = loc["position"]
            st, text = repl.run(LUA % (x, y, z + 1.0, a.radius), ad.sess)
            rows = []
            for line in text.splitlines():
                if line.startswith("npc|"):
                    f = line.split("|")
                    rows.append({"id": f[1], "distance_m": float(f[2]), "pos": f[3], "record": f[4],
                                 "appearance": f[5], "crowd": f[6], "quest": f[7]})
            rows.sort(key=lambda r: r["distance_m"])
            for r in rows:
                print(i, r["distance_m"], r["record"], r["appearance"], r["crowd"], r["quest"], r["pos"])
            rounds.append(rows)
    finally:
        ad.close()
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_npc_look")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, a.location + ".json"), "w") as f:
        json.dump({"location": a.location, "radius_m": a.radius, "rounds": rounds}, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
