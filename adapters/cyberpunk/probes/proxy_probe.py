"""Are the people near the rig drawn? (QC round 11, Cherry Blossom Market clip, camera 00: two men walking
down the market's stairs were not drawn in clip frames 1-25, their bag hanging in the air where one of them
was, and drawn from clip frame 26.)

A Cyberpunk character has two looks: its full meshes (garments, head, body: entSkinnedMeshComponent and
entGarmentSkinnedMeshComponent) and one low-detail AppearanceProxyMesh, which the game shows instead when
the character is far from the player. This probe sets up a take's place as the take loop does (the take's
cameras prepared, the subject hidden: devices off, world held, player parked, census; the exposure metered),
puts the camera at one of the take's shots and then, for --steps time steps of 1/30 s, takes a picture and
lists every character within --radius m of the player: distance to the player and to the camera, height,
how many full meshes are on, whether the proxy is on, and whether it is in the camera's view.

    uv run --project . python -m adapters.cyberpunk.probes.proxy_probe <take dir> [--shot <shot name>]
        [--steps 3] [--radius 60] [--set key=value ...] [--label NAME] [--force-full]

--force-full calls the session's people_full command (cam_session.lua) after the hold, as a take does with
the adapter setting full_people.

Writes out/probes/cyberpunk_proxy/<location>_<label>/: step_NN.bmp, people.jsonl (one line per step and
person), report.json.
"""
import argparse
import json
import os
import sys

import numpy as np

from capture import paths as capture_paths

from ..adapter import CyberpunkAdapter

LUA = r"""
local p = Game.GetPlayer()
local pp = p:GetWorldPosition()
local cam = Vector4.new(%f, %f, %f, 1)
for _, e in ipairs(p:GetEntitiesAroundObject(%f)) do
  local ok, isn = pcall(function() return e:IsNPC() end)
  if ok and isn then
    local on, all, proxy = 0, 0, -1
    local okc, comps = pcall(function() return e:GetComponents() end)
    for _, c in ipairs(okc and comps or {}) do
      local cn = c:GetClassName().value
      if cn:find('SkinnedMesh') then
        if c:GetName().value == 'AppearanceProxyMesh' then
          proxy = c:IsEnabled() and 1 or 0
        else
          all = all + 1
          if c:IsEnabled() then on = on + 1 end
        end
      end
    end
    local q = e:GetWorldPosition()
    out(string.format('%%s %%.3f %%.3f %%.3f %%d %%d %%d %%s', tostring(e:GetEntityID().hash), q.x, q.y, q.z, on, all, proxy,
      select(2, pcall(function() return e:GetCurrentAppearanceName().value end)) or '?'))
  end
end
"""


FULLON = r"""
local p = Game.GetPlayer()
local n = 0
for _, e in ipairs(p:GetEntitiesAroundObject(%f)) do
  local ok, isn = pcall(function() return e:IsNPC() end)
  if ok and isn then
    local on, comps = 0, {}
    for _, c in ipairs(e:GetComponents()) do
      local cn = c:GetClassName().value
      if cn:find('SkinnedMesh') and c:GetName().value ~= 'AppearanceProxyMesh' then
        comps[#comps + 1] = c
        if c:IsEnabled() then on = on + 1 end
      end
    end
    if on == 0 and #comps > 0 then
      for _, c in ipairs(comps) do c:Toggle(true) end
      n = n + 1
    end
  end
end
out('switched', n)
"""


def people(ad, cam, radius):
    txt = ad.eval(LUA % (cam[0], cam[1], cam[2], radius))
    rows = []
    for line in txt.splitlines():
        f = line.split()
        if len(f) < 8:
            continue
        rows.append({"id": f[0], "pos": [float(f[1]), float(f[2]), float(f[3])], "full_on": int(f[4]),
                     "full_all": int(f[5]), "proxy": int(f[6]), "appearance": f[7]})
    return rows


def in_view(shot, p, aspect=16 / 9):
    d = np.asarray(p, float) - np.asarray(shot["pos"], float)
    z = float(np.dot(d, shot["fwd"]))
    if z <= 0.1:
        return False
    th = np.tan(np.radians(shot["vfov_deg"] / 2))
    return abs(np.dot(d, shot["right"]) / z) <= th * aspect and abs(np.dot(d, shot["up"]) / z) <= th


def diff_blocks(pa, pb, bs=16, th=20.0):
    from PIL import Image
    a = np.asarray(Image.open(pa).convert("L"), np.float32)
    b = np.asarray(Image.open(pb).convert("L"), np.float32)
    d = np.abs(a - b)
    h, w = d.shape
    blk = d[:h // bs * bs, :w // bs * bs].reshape(h // bs, bs, w // bs, bs).mean((1, 3))
    return {"mean": round(float(d.mean()), 3), "blocks": int((blk > th).sum())}


def region_mean(p, box):
    from PIL import Image
    x, y, w, h = (float(v) for v in box.split(","))
    im = np.asarray(Image.open(p).convert("RGB"), np.float32)
    H, W = im.shape[:2]
    return round(float(im[int(y * H):int((y + h) * H), int(x * W):int((x + w) * W)].mean()), 2)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--shot", help="shot name in shots.json (default: the first shot of camera 00)")
    ap.add_argument("--steps", type=int, default=3)
    ap.add_argument("--radius", type=float, default=60.0)
    ap.add_argument("--settle", type=int, default=240)
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--label", default="probe")
    ap.add_argument("--force-full", action="store_true")
    ap.add_argument("--actions", default="",
                    help="after the hold, comma-separated: shot (a picture at the shot's pose), census<m>, park, unpark, "
                         "wait<frames>, step; pictures are compared with the first (blocks of 16 px over 20 levels)")
    ap.add_argument("--region", help="x,y,w,h (fractions; several separated by ;): their mean brightness is printed for every shot of --actions")
    ap.add_argument("--census-after", type=float, default=0.0,
                    help="with census_m=0: a picture, then a census of this many metres in the held world, then the same picture")
    a = ap.parse_args(argv)
    tk = json.load(open(os.path.join(a.take, "take.json")))
    shots = json.load(open(os.path.join(a.take, "shots.json")))
    every = [s for st in shots["steps"] for s in st["shots"]]
    shot = next(s for s in every if (a.shot and s["name"] == a.shot) or (not a.shot and "temporal_00" in s["name"]))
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
    out = os.path.join(capture_paths.OUT, "probes", "cyberpunk_proxy", "%s_%s" % (loc["id"], a.label))
    os.makedirs(out, exist_ok=True)
    report = {"take": a.take, "shot": shot["name"], "settings": over, "steps": []}
    try:
        ad.go_to(loc["position"], loc["facing_deg"])
        ad.set_clock(tk["settings"].get("clock") or "12:00")
        ad.prepare_take(shots)
        ad.hide_subject(True)
        ad.begin_frozen(shot)
        first_pic = None
        for i, act in enumerate([x for x in a.actions.split(",") if x]):
            if act == "shot":
                p = os.path.join(out, "act_%02d.bmp" % i)
                ad.set_camera(shot)
                ad.capture(p, a.settle)
                first_pic = first_pic or p
                st = ad.sess.cmd("state")
                row = {"act": i, "shot": os.path.basename(p), "player": st.get("player"), "vs_first": diff_blocks(first_pic, p)}
                if a.region:
                    row["region_mean"] = [region_mean(p, b) for b in a.region.split(";")]
                print(json.dumps(row), flush=True)
            elif act.startswith("census") and "x" in act:
                # censusDxN: N censuses of D m in a row
                d, n = act[6:].split("x")
                for _ in range(int(n)):
                    ad.sess.cmd("census", d or "25", timeout=120)
                ad._park()
            elif act.startswith("census"):
                print("census", ad.sess.cmd("census", act[6:] or "25", timeout=120).get("census_known"), flush=True)
                ad._park()
            elif act.startswith("park"):
                # park<d>: the player parked d m under the spot (park: the take's depth)
                ad.sess.cmd("park", "%.3f" % float(act[4:] or ad.settings.get("park_depth") or 12.0))
                ad.sess.cmd("anchor")
            elif act == "unpark":
                ad.sess.cmd("unpark")
                ad.sess.cmd("anchor")
            elif act.startswith("wait"):
                ad.wait_frames(int(act[4:]))
            elif act.startswith("fullon"):
                # every character within the radius whose full meshes are all off gets them all on (a test: the
                # game's own choice of parts is not known here, so variant garments may show together)
                print("fullon", ad.eval(FULLON % float(act[6:] or a.radius)).strip(), flush=True)
            elif act == "step":
                print("step", json.dumps(ad.advance(1 / 30.0)), flush=True)
            elif act.startswith("opt"):
                # opt<Category/Path>:<Key>=<value>: an engine option set (the session gives it back at its end)
                name, value = act[3:].split("=", 1)
                cat, key = name.split(":", 1)
                print(act, ad.sess.cmd("option", "set %s %s %s" % (cat, key, value)).get("option"), flush=True)
            elif act.startswith("clockrun"):
                # the real-time clock let run for N frames, the world held (lock_exposure true keeps the exposure)
                ad._hold_clock(False)
                ad.wait_frames(int(act[8:] or 90))
                ad._hold_clock(True)
            elif act.startswith("look"):
                # the camera turned by this many degrees about the vertical from the shot's pose (look0: the shot)
                yaw = np.radians(float(act[4:] or 0))
                c, s_ = np.cos(yaw), np.sin(yaw)
                rz = np.array([[c, -s_, 0], [s_, c, 0], [0, 0, 1]])
                turned = dict(shot, right=list(rz @ shot["right"]), fwd=list(rz @ shot["fwd"]), up=list(rz @ shot["up"]))
                ad.set_camera(turned)
                ad.wait_frames(60)
        if a.census_after:
            ad.set_camera(shot)
            ad.capture(os.path.join(out, "census_before.bmp"), a.settle)
            r = ad.sess.cmd("census", "%.1f" % a.census_after, timeout=120)
            ad._park()
            ad.set_camera(shot)
            ad.capture(os.path.join(out, "census_after.bmp"), a.settle)
            report["census_known"] = r.get("census_known")
            print("census", r.get("census_known"), flush=True)
        if a.force_full:
            print("people_full:", ad.sess.cmd("people_full", "%.1f" % a.radius, timeout=120), flush=True)
        with open(os.path.join(out, "people.jsonl"), "w") as pf:
            for k in range(a.steps + 1):
                if k:
                    print("step", json.dumps(ad.advance(1 / 30.0)), flush=True)
                ad.set_camera(shot)
                ad.capture(os.path.join(out, "step_%02d.bmp" % k), a.settle)
                st = ad.sess.cmd("state")
                pl = [float(v) for v in st["player"].split()] if isinstance(st.get("player"), str) else None
                rows = people(ad, shot["pos"], a.radius)
                n_view = n_view_proxy = 0
                for r in rows:
                    r["step"] = k
                    r["cam_m"] = round(float(np.linalg.norm(np.asarray(r["pos"]) - np.asarray(shot["pos"]))), 2)
                    if pl:
                        r["player_m"] = round(float(np.linalg.norm(np.asarray(r["pos"]) - np.asarray(pl))), 2)
                    r["in_view"] = bool(in_view(shot, np.asarray(r["pos"]) + [0, 0, 0.9]))
                    n_view += r["in_view"]
                    n_view_proxy += r["in_view"] and r["proxy"] == 1
                    pf.write(json.dumps(r) + "\n")
                summ = {"step": k, "people": len(rows), "proxy": sum(r["proxy"] == 1 for r in rows),
                        "full": sum(r["full_on"] > 0 for r in rows),
                        "neither": sum(r["proxy"] != 1 and r["full_on"] == 0 for r in rows),
                        "in_view": n_view, "in_view_proxy": n_view_proxy}
                near_proxy = sorted(r["cam_m"] for r in rows if r["proxy"] == 1)
                far_full = sorted((r["cam_m"] for r in rows if r["full_on"] > 0), reverse=True)
                summ["nearest_proxy_cam_m"] = near_proxy[:3]
                summ["farthest_full_cam_m"] = far_full[:3]
                print(json.dumps(summ), flush=True)
                report["steps"].append(summ)
    finally:
        ad.close()
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(report, f, indent=1)
    print("wrote", out)


if __name__ == "__main__":
    main(sys.argv[1:])
