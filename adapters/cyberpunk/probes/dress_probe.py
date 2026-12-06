"""What a character looks like in each of several appearances, in one held instant at a take's shot
(QC round 12, cyberpunk-084/085: Badlands' smoker, a crowd "doll" (Character.SexworkerFemale), drawn as one
glossy red-orange body with a magenta smoke puff; her appearance is picked at random per spawn).

    uv run --project . python -m adapters.cyberpunk.probes.dress_probe <take dir> --shot NAME
        --match doll --appearances "service__sexworker_wa_doll_08,service__sexworker_wa_01,remove"

The character is the one nearest the rig whose appearance name contains --match. "remove" takes her out of
the scene (as the session's remove does). Writes out/probes/cyberpunk_dress/<location>/: one JPEG per
appearance, a crop sheet around her (sheet.jpg) and report.json (the appearance the game reports after each change).
"""
import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter
from . import repl

FIND = r"""
local best, bd
local player = Game.GetPlayer()
for _, e in ipairs(player:GetEntitiesAroundObject(60)) do
  local ok, a = pcall(function() return NameToString(e:GetCurrentAppearanceName()) end)
  if ok and a:find('%s', 1, true) then
    local p = e:GetWorldPosition()
    local d = math.sqrt((p.x - %f) ^ 2 + (p.y - %f) ^ 2)
    if not bd or d < bd then best, bd = e, d end
  end
end
if not best then return 'none' end
E.her = best
local p = best:GetWorldPosition()
return string.format('%%s|%%.3f %%.3f %%.3f', NameToString(best:GetCurrentAppearanceName()), p.x, p.y, p.z)
"""

CHANGE = r"""
pcall(function() E.her:ScheduleAppearanceChange('%s') end)
after(30, function() done(NameToString(E.her:GetCurrentAppearanceName())) end)
return ASYNC
"""

REMOVE = r"""
local e = E.her
local p = e:GetWorldPosition()
Game.GetTeleportationFacility():Teleport(e, Vector4.new(p.x, p.y, p.z - 300.0, 1), EulerAngles.new(0, 0, e:GetWorldYaw()))
after(5, function() pcall(function() e:Dispose() end) done('removed') end)
return ASYNC
"""


def project(shot, p, size):
    c, f, u = (np.asarray(shot[k], float) for k in ("pos", "fwd", "up"))
    r = np.cross(f, u)
    v = np.asarray(p, float) - c
    z = v @ f
    fy = size[1] / 2 / math.tan(math.radians(shot["vfov_deg"]) / 2)
    return size[0] / 2 + fy * (v @ r) / z, size[1] / 2 - fy * (v @ u) / z


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--shot", required=True)
    ap.add_argument("--match", default="doll")
    ap.add_argument("--appearances", required=True)
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    by = {s["name"]: s for st in shots["steps"] for s in st["shots"]}
    shot = by[a.shot]
    loc = tk["location"]
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_dress", loc["id"])
    os.makedirs(out, exist_ok=True)
    ad = CyberpunkAdapter({})
    ad.ensure_ready(restart=False)
    ad.open()
    rep = {"take": a.take, "shot": a.shot, "phases": []}
    crops = []
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        ad.begin_frozen(shot)
        x, y, _ = loc["position"]
        st, found = repl.run(FIND % (a.match, x, y), ad.sess)
        found = found.strip()
        print("found", found)
        if found == "none":
            return 1
        app0, pos = found.split("|")
        her = [float(v) for v in pos.split()]
        her[2] += 1.0
        for name in ["(as spawned)"] + a.appearances.split(","):
            if name == "remove":
                _, got = repl.run(REMOVE, ad.sess)
            elif name != "(as spawned)":
                _, got = repl.run(CHANGE % name, ad.sess)
            else:
                got = app0
            got = got.strip()
            ad.set_camera(shot)
            p = os.path.join(out, "%02d.bmp" % len(rep["phases"]))
            ad.capture(p, None)
            img = Image.open(p).convert("RGB")
            img.save(p[:-4] + ".jpg", quality=92)
            os.remove(p)
            u, v = project(shot, her, img.size)
            crops.append(img.crop((int(u - 300), int(v - 420), int(u + 300), int(v + 420))))
            rep["phases"].append({"asked": name, "got": got, "file": os.path.basename(p[:-4] + ".jpg")})
            print(name, "->", got)
    finally:
        ad.close()
    w, h = crops[0].size
    sheet = Image.new("RGB", (w * len(crops), h))
    for i, c in enumerate(crops):
        sheet.paste(c, (i * w, 0))
    sheet.save(os.path.join(out, "sheet.jpg"), quality=90)
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(rep, f, indent=1)
    print(json.dumps(rep, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
