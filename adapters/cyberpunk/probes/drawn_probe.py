"""Which people in a camera's view does the game actually draw? (QC round 17, cyberpunk-093: at Kabuki a woman
listed from clip frame 2 at 35 m from camera 16 was drawn only from clip frame 7, the 'listed but not drawn' kind
of cyberpunk-078/082.)

Sets up a take's place as the take loop does (cameras prepared, world held, player parked, census), puts the camera
at one shot and, in one held instant, captures the picture, takes every character's meshes off (all its skinned mesh
components toggled off, the proxy included), captures again and puts them back. A person the game draws changes its
box between the two pictures; a person in view whose box does not change is not drawn (or hidden behind something:
look at the crops). Per person: the box's change, distance to the lens and to the parked player, full meshes on of
all, whether the low-detail AppearanceProxyMesh is on. Then --steps time steps of 1/30 s, the same each step.

    uv run --project . python -m adapters.cyberpunk.probes.drawn_probe <take dir> --shot NAME [--steps 0]
        [--radius 60] [--set key=value ...] [--label NAME] [--fix none|full|proxy|stream] [--fix-at 0]

--fix, applied after the hold (before step --fix-at) to every character within --radius whose full meshes are all
off: 'full' switches its full meshes on and the proxy off, 'proxy' switches its proxy on, 'stream' asks for its
appearance again (ScheduleAppearanceChange to its own appearance).

Writes out/probes/cyberpunk_drawn/<location>_<label>/: step_NN_on.bmp, step_NN_off.jpg, people.jsonl, crops sheet
per step (people in view, on | off), report.json.
"""
import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter

# E (the session's lasting table) keeps the toggled components between the two chunks
LIST = r"""
local p = Game.GetPlayer()
local pp = p:GetWorldPosition()
E.hidden = {}
local R = %f
local ents, seen = {}, {}
local function add(e)
  local ok, k = pcall(function() return tostring(e:GetEntityID().hash) end)
  if ok and k and not seen[k] then seen[k] = true; ents[#ents + 1] = e end
end
for _, e in ipairs(p:GetEntitiesAroundObject(R)) do add(e) end
-- the targeting system's query has its own limit of 128 parts and counts no props (as the session's listing)
for _, ofs in ipairs({ {0, 0}, {25, 0}, {-25, 0}, {0, 25}, {0, -25} }) do
  local q = TSQ_NPC()
  q.maxDistance = R
  q.testedSet = TargetingSet.Complete
  local _, parts = Game.GetTargetingSystem():GetTargetParts(p, q)
  for _, part in ipairs(parts or {}) do
    local ok, e = pcall(function() return TS_TargetPartInfo.GetComponent(part):GetEntity() end)
    if ok and e then add(e) end
  end
  break
end
for _, e in pairs(E.known or {}) do if IsDefined(e) then add(e) end end
for _, e in ipairs(ents) do
  local ok, isn = pcall(function() return e:IsNPC() end)
  if ok and isn then
    local on, all, proxy = 0, 0, -1
    local okc, comps = pcall(function() return e:GetComponents() end)
    local mine = {}
    for _, c in ipairs(okc and comps or {}) do
      local cn = c:GetClassName().value
      if cn:find('SkinnedMesh') or cn:find('MeshComponent') then
        local en = c:IsEnabled()
        if c:GetName().value == 'AppearanceProxyMesh' then
          proxy = en and 1 or 0
        elseif cn:find('SkinnedMesh') then
          all = all + 1
          if en then on = on + 1 end
        end
        if en and %s then mine[#mine + 1] = c end
      end
    end
    local q = e:GetWorldPosition()
    local key = tostring(e:GetEntityID().hash)
    E.hidden[key] = mine
    local quest = select(2, pcall(function() return e:IsQuest() end)) == true
    local crowd = select(2, pcall(function() return e:IsCrowd() end)) == true
    out(string.format('%%s %%.3f %%.3f %%.3f %%d %%d %%d %%d %%d %%s', key, q.x, q.y, q.z, on, all, proxy,
      quest and 1 or 0, crowd and 1 or 0,
      select(2, pcall(function() return e:GetCurrentAppearanceName().value end)) or '?'))
  end
end
"""

TOGGLE = r"""
local n = 0
for _, comps in pairs(E.hidden or {}) do
  for _, c in ipairs(comps) do pcall(function() c:Toggle(%s) end); n = n + 1 end
end
out('toggled', n)
"""

FIX = r"""
local p = Game.GetPlayer()
local n = 0
for _, e in ipairs(p:GetEntitiesAroundObject(%f)) do
  local ok, isn = pcall(function() return e:IsNPC() end)
  if ok and isn then
    local on, full, proxy = 0, {}, nil
    for _, c in ipairs(e:GetComponents()) do
      local cn = c:GetClassName().value
      if cn:find('SkinnedMesh') then
        if c:GetName().value == 'AppearanceProxyMesh' then proxy = c
        else full[#full + 1] = c; if c:IsEnabled() then on = on + 1 end end
      end
    end
    if on == 0 then
      local how = '%s'
      if how == 'full' and #full > 0 then
        for _, c in ipairs(full) do c:Toggle(true) end
        if proxy then proxy:Toggle(false) end
        n = n + 1
      elseif how == 'proxy' and proxy then
        proxy:Toggle(true); n = n + 1
      elseif how == 'stream' then
        pcall(function() e:ScheduleAppearanceChange(e:GetCurrentAppearanceName()) end); n = n + 1
      end
    end
  end
end
out('fixed', n)
"""


def project(shot, p, W, H):
    d = np.asarray(p, float) - np.asarray(shot["pos"], float)
    z = float(np.dot(d, shot["fwd"]))
    if z <= 0.3:
        return None
    f = (H / 2) / math.tan(math.radians(shot["vfov_deg"] / 2))
    return W / 2 + float(np.dot(d, shot["right"])) / z * f, H / 2 - float(np.dot(d, shot["up"])) / z * f, z


def box(shot, pos, W, H):
    """Pixel box of a 1.85 m person standing at pos (feet), 0.8 m wide; None out of view."""
    a = project(shot, np.asarray(pos) + [0, 0, 1.85], W, H)
    b = project(shot, pos, W, H)
    if not a or not b:
        return None
    cx = (a[0] + b[0]) / 2
    h = abs(b[1] - a[1])
    w = max(4.0, h * 0.45)
    x0, x1, y0, y1 = cx - w / 2, cx + w / 2, min(a[1], b[1]), max(a[1], b[1])
    if x1 < 0 or x0 > W or y1 < 0 or y0 > H:
        return None
    return [int(max(0, x0)), int(max(0, y0)), int(min(W, x1)), int(min(H, y1))], b[2]


def people(ad, radius, only_enabled=True):
    txt = ad.eval(LIST % (radius, "true" if only_enabled else "true"))
    rows = []
    for line in txt.splitlines():
        f = line.split()
        if len(f) < 10:
            continue
        rows.append({"id": f[0], "pos": [float(f[1]), float(f[2]), float(f[3])], "full_on": int(f[4]),
                     "full_all": int(f[5]), "proxy": int(f[6]), "quest": int(f[7]), "crowd": int(f[8]),
                     "appearance": f[9]})
    return rows


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--shot", required=True)
    ap.add_argument("--steps", type=int, default=0)
    ap.add_argument("--radius", type=float, default=60.0)
    ap.add_argument("--settle", type=int, default=240)
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--label", default="probe")
    ap.add_argument("--fix", default="none")
    ap.add_argument("--fix-at", type=int, default=0)
    ap.add_argument("--min-m", type=float, default=8.0)
    ap.add_argument("--opt", action="append", default=[],
                    help="an engine option set after the hold, 'Category Key=value' (given back when the session ends)")
    ap.add_argument("--others-wait", type=int, default=0,
                    help="with --take-like: the clip frame's other cameras only shown this many frames each, not captured")
    ap.add_argument("--step-views", default="",
                    help="comma-separated shot names: the view each step k (1, 2, ...) is taken at, in turn (setting step_view)")
    ap.add_argument("--no-toggle", action="store_true",
                    help="pictures only: no meshes taken off (the off picture is the on picture), to see what the toggling itself does")
    ap.add_argument("--take-like", action="store_true",
                    help="the take loop's pre-roll (preroll_steps with preroll_views) first, and every step the clip "
                         "frame's other shots captured before --shot's camera (its shot of that clip frame), as a take does")
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    shot = next(s for st in shots["steps"] for s in st["shots"] if s["name"] == a.shot)
    over = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        try:
            over[k] = json.loads(v)
        except ValueError:
            over[k] = v
    settings = dict((tk["settings"].get("adapter") or {}), **over)
    ad = CyberpunkAdapter(settings)
    ad.ensure_ready(restart=False)
    ad.open()
    loc = tk["location"]
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_drawn", "%s_%s" % (loc["id"], a.label))
    os.makedirs(out, exist_ok=True)
    report = {"take": a.take, "shot": a.shot, "settings": over, "fix": a.fix, "steps": []}
    pf = open(os.path.join(out, "people.jsonl"), "w")
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        print("chunks_cut", getattr(ad, "chunks_cut", None), flush=True)
        ad.begin_frozen(shot)
        for o in a.opt:
            name, value = o.split("=", 1)
            cat, key = name.split(" ", 1)
            print("option", o, ad.sess.cmd("option", "set %s %s %s" % (cat, key, value)).get("option"), flush=True)
        report["options"] = a.opt
        cam = a.shot.split("_", 1)[1].rsplit("_", 1)[0]
        steps = shots["steps"]
        if a.take_like:
            n = int(getattr(ad, "preroll_steps", 0) or 0)
            views, seen_c = [], set()
            for st_ in steps:
                for sh in st_["shots"]:
                    c = sh["name"].split("_", 1)[1].rsplit("_", 1)[0]
                    if c not in seen_c or (st_["frame"] % 6 == 0 and "moving" in c):
                        seen_c.add(c)
                        views.append(sh)
            views = views[:max(0, n - 2)]
            for i in range(n):
                ad.set_camera(views[i] if i < len(views) else steps[0]["shots"][0])
                ad.advance(1 / 30.0)
            print("pre-roll", n, "steps", flush=True)
        ids_before = None
        for k in range(a.steps + 1):
            if k:
                sv = [v for v in a.step_views.split(",") if v]
                if sv:
                    ad.settings["step_view"] = sv[(k - 1) % len(sv)]
                print("step", ad.settings.get("step_view"), json.dumps(ad.advance(1 / 30.0)), flush=True)
            if a.fix != "none" and k == a.fix_at:
                print(ad.eval(FIX % (a.radius, a.fix)).strip(), flush=True)
            if a.take_like and k < len(steps):
                own = [sh for sh in steps[k]["shots"] if cam in sh["name"]]
                shot = own[0] if own else shot
                for sh in ad.prepare_order(steps[k]["shots"]) if hasattr(ad, "prepare_order") else steps[k]["shots"]:
                    if sh is shot or cam in sh["name"]:
                        continue
                    ad.set_camera(sh)
                    if a.others_wait:
                        ad.wait_frames(a.others_wait)
                    else:
                        ad.capture(os.path.join(out, "other.bmp"), None)
            ad.set_camera(shot)
            pon = os.path.join(out, "step_%02d_on.bmp" % k)
            ad.capture(pon, a.settle)
            st = ad.sess.cmd("state")
            pl = np.asarray([float(v) for v in st["player"].split()])
            rows = people(ad, a.radius)
            poff = os.path.join(out, "step_%02d_off.bmp" % k)
            if a.no_toggle:
                import shutil
                shutil.copyfile(pon, poff)
            else:
                print(ad.eval(TOGGLE % "false").strip(), flush=True)
                ad.set_camera(shot)
                ad.capture(poff, 60)
                print(ad.eval(TOGGLE % "true").strip(), flush=True)
            A = np.asarray(Image.open(pon).convert("RGB"), np.float32)
            B = np.asarray(Image.open(poff).convert("RGB"), np.float32)
            H, W = A.shape[:2]
            tiles = []
            ids_now = {r["id"] for r in rows}
            summ_new = sorted(ids_now - ids_before) if ids_before is not None else []
            summ_gone = sorted(ids_before - ids_now) if ids_before is not None else []
            ids_before = ids_now
            summ = {"new_ids": summ_new, "gone_ids": summ_gone, "step": k, "people": len(rows), "in_view": 0, "drawn": 0, "not_drawn": [], "whole_diff": round(float(np.abs(A - B).mean()), 3)}
            for r in rows:
                bx = box(shot, r["pos"], W, H)
                r["step"] = k
                r["new"] = r["id"] in summ_new
                r["player_m"] = round(float(np.linalg.norm(np.asarray(r["pos"]) + [0, 0, 0.9] - pl)), 2)
                r["player_xy_m"] = round(float(np.linalg.norm(np.asarray(r["pos"][:2]) - pl[:2])), 2)
                if bx:
                    (x0, y0, x1, y1), z = bx
                    r["lens_m"] = round(z, 2)
                    r["box"] = [x0, y0, x1, y1]
                    if (x1 - x0) * (y1 - y0) > 0 and z >= a.min_m:
                        d = np.abs(A[y0:y1, x0:x1] - B[y0:y1, x0:x1]).mean(axis=2)
                        r["box_diff"] = round(float(d.mean()), 2)
                        r["box_share_over_12"] = round(float((d > 12).mean()), 4)
                        summ["in_view"] += 1
                        drawn = r["box_share_over_12"] >= 0.02
                        r["drawn"] = drawn
                        if drawn:
                            summ["drawn"] += 1
                        else:
                            summ["not_drawn"].append({k2: r[k2] for k2 in ("id", "lens_m", "player_m", "full_on", "full_all", "proxy", "crowd", "box", "box_share_over_12")})
                        pad = int((y1 - y0) * 0.4) + 6
                        cx0, cy0, cx1, cy1 = max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)
                        ia = Image.fromarray(A[cy0:cy1, cx0:cx1].astype(np.uint8)).resize((120, 160))
                        ib = Image.fromarray(B[cy0:cy1, cx0:cx1].astype(np.uint8)).resize((120, 160))
                        t = Image.new("RGB", (240, 176))
                        t.paste(ia, (0, 16))
                        t.paste(ib, (120, 16))
                        ImageDraw.Draw(t).text((2, 2), "%s %.0fm p%.0f %s%s" % (r["id"][-5:], z, r["player_m"],
                                                 "F" if r["full_on"] else "-", "P" if r["proxy"] == 1 else "-"),
                                                 fill=(255, 255, 0) if drawn else (255, 60, 60))
                        tiles.append(t)
                pf.write(json.dumps(r) + "\n")
            pf.flush()
            summ["new_people"] = [{k2: r.get(k2) for k2 in ("id", "appearance", "pos", "lens_m", "player_m", "full_on", "proxy",
                                                            "crowd", "drawn", "box_share_over_12")} for r in rows if r["new"]]
            if tiles:
                cols = 8
                S = Image.new("RGB", (240 * cols, 176 * ((len(tiles) + cols - 1) // cols)))
                for i, t in enumerate(tiles):
                    S.paste(t, ((i % cols) * 240, (i // cols) * 176))
                S.save(os.path.join(out, "crops_%02d.jpg" % k), quality=85)
            Image.fromarray(B.astype(np.uint8)).save(poff.replace(".bmp", ".jpg"), quality=85)
            os.remove(poff)
            print(json.dumps(summ), flush=True)
            report["steps"].append(summ)
    finally:
        pf.close()
        json.dump(report, open(os.path.join(out, "report.json"), "w"), indent=1)
        ad.close()


if __name__ == "__main__":
    main(sys.argv[1:])
