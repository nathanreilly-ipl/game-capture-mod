"""What is the thing at one pixel of a take's shot? (QC round 9, cyberpunk-057: Kabuki's large board over the
scaffolding shows hard-edged black blotches at some clip frames and not at others.)

A ray from the shot's camera through the pixel, against the static scene; then every entity the game lists
within --radius of the player, sorted by distance from the hit, with its class, whether it is a device and
its device state, its appearance and its mesh components.

    uv run --project . python -m adapters.cyberpunk.probes.board_entity_probe --take <take dir>
        [--shot t001_near_temporal_00_000] [--pixel 0.60,0.08] [--radius 60] [--near 8]
"""
import json
import math
import os
import sys

import numpy as np

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter

LIST = r"""
local hx, hy, hz, radius, near = %f, %f, %f, %f, %f
local player = Game.GetPlayer()
local rows = {}
for _, e in ipairs(player:GetEntitiesAroundObject(radius)) do
  local p = e:GetWorldPosition()
  local d = math.sqrt((p.x - hx) ^ 2 + (p.y - hy) ^ 2 + (p.z - hz) ^ 2)
  if d < near then
    local cls = tostring(e:GetClassName().value)
    local dev = select(2, pcall(function() return e:IsDevice() end)) == true
    local on = dev and tostring(select(2, pcall(function() return e:GetDevicePS():GetDeviceState().value end))) or ''
    local app = tostring(select(2, pcall(function() return e:GetCurrentAppearanceName().value end)))
    local rec = tostring(select(2, pcall(function() return TweakDBInterface.GetRecord(e:GetRecordID()):GetID().value end)))
    local comps = {}
    local ok, cs = pcall(function() return e:GetComponents() end)
    if ok and cs then
      for _, c in ipairs(cs) do
        local cn = tostring(c:GetClassName().value)
        if cn:find('Mesh') or cn:find('Decal') or cn:find('Light') or cn:find('Cloth') or cn:find('Screen') or cn:find('Effect') then
          local mesh = tostring(select(2, pcall(function() return ResRef.ToString(c.mesh.hash) end)))
          local mapp = tostring(select(2, pcall(function() return c.meshAppearance.value end)))
          comps[#comps + 1] = cn .. ':' .. tostring(c:GetName().value) .. '[' .. mesh .. '|' .. mapp .. ']'
        end
      end
    end
    rows[#rows + 1] = { d, string.format('%%.2f m  %%s  dev=%%s %%s  app=%%s  rec=%%s  pos=%%.2f,%%.2f,%%.2f  id=%%s  comps=%%s', d, cls,
      tostring(dev), on, app, rec, p.x, p.y, p.z, tostring(e:GetEntityID().hash), table.concat(comps, ' ; ')) }
  end
end
table.sort(rows, function(a, b) return a[1] < b[1] end)
for _, r in ipairs(rows) do out(r[2]) end
return #rows
"""


def arg(argv, name, default):
    return argv[argv.index(name) + 1] if name in argv else default


def main(argv):
    take = arg(argv, "--take", None)
    want = arg(argv, "--shot", "t001_near_temporal_00_000")
    px, py = (float(v) for v in arg(argv, "--pixel", "0.60,0.08").split(","))
    radius, near = float(arg(argv, "--radius", "60")), float(arg(argv, "--near", "8"))
    tk = json.load(open(os.path.join(take, "take.json")))
    shots = json.load(open(os.path.join(take, "shots.json")))
    shot = next(s for st in shots["steps"] for s in st["shots"] if s["name"] == want)
    pos, fwd, up, right = (np.asarray(shot[k], float) for k in ("pos", "fwd", "up", "right"))
    t = math.tan(math.radians(float(shot["vfov_deg"])) / 2)
    d = fwd + (px - 0.5) * 2 * t * (16 / 9) * right + (0.5 - py) * 2 * t * up
    d /= np.linalg.norm(d)
    ad = CyberpunkAdapter({})
    ad.ensure_ready(restart=False)
    ad.open()
    try:
        if "--no-go" not in argv:
            loc = tk["location"]
            ad.go_to(loc["position"], loc["facing_deg"])
        hit, pts, _ = ad.raycast([pos], [pos + 120 * d])
        print("ray from", pos.round(2).tolist(), "dir", d.round(3).tolist(), "hit", bool(hit[0]), pts[0].round(2).tolist())
        h = pts[0] if hit[0] else pos + 30 * d
        text = ad.eval(LIST % (h[0], h[1], h[2], radius, near), timeout=120)
        print(text)
        out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_board")
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "entities_%s.txt" % want), "w") as f:
            f.write("hit %s\n%s" % (h.tolist(), text))
    finally:
        ad.close()


if __name__ == "__main__":
    main(sys.argv[1:])
