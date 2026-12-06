"""Does GTA V's eye adapt in a held world over a take's sweep, and can its adaptation be stopped?

The pool's Vespucci Beach park take (2026-12-05, capture review 2026-12-06): every fixed camera 8-10 levels
of 255 brighter at clip frames 2, 53 and 104, the frames after the multirig's sweeps (clip frames 1, 52, 103:
1,100-2,500 shots, about 88,000 rendered frames in a held world), then back to the steady level over about
five clip frames (near_freecam_12: 172.4 at 1, 171.0 at 2, 160.9 from 6 to 52, 171.0 at 53 ...). GTA V's eye
is known to adapt slowly in a held world (docs/VISUAL_CHECKS.md B1; SET_EXPOSURETWEAK did not hold it).

At the take's location, the world held at the take's first shot: the target (a fixed camera of clip frame 1)
captured, then the take's own sweep poses of clip frame 1 rendered for `--settle` frames each (no capture),
the target captured again, then after `--back` more frames on it. Then the visual settings of the eye's
adaptation looked for in the game's memory (the hash of each name, joaat; and the values found, as floats in
the exe image's writable pages), the candidates written (`--write`, e.g. mult=0) and the sweep test run again.

    CAPTURE_INSTANCE=50 CAPTURE_DISPLAY=:102 uv run --project . python -m adapters.gtav.probes.adaptation_probe \
        --take <take dir> [--target near_freecam_12_000] [--sweep near_sweep_wide_t000] [--poses 150] \
        [--phases sweep,find,write,sweep] [--write mult=0,min=0,max=0]
    phases: sweep; takelike:<n> (n clip frames of every other fixed camera, a step between); steps:<camera>:<n> (n steps of 1/30 s with the camera at that clip-frame-1 pose, or first,
    the target after each); find; write

Writes report.json and small pictures under out/probes/gtave_adaptation/<stamp>/.

The take itself (capture_log.jsonl, every shot against the same camera at clip frame 1): inside a held clip frame
the whole picture brightens shot by shot (clip frame 52: 0.931 -> 0.942 of clip frame 1 over its 130 fixed-camera
shots, 3.3 min; 0.98-0.99 through its sweep, 30 min), and every step darkens it again by about 1-2%, so the fixed
cameras settle at 0.934 between sweeps and jump back after each one. The pool's Venice take the same day: no such
change (+0.02 levels after sweeps on average).

Not reproduced here (instance 50, 2026-12-06, the take's location, clock and first pose; 5 runs): the target
moved 172.66 -> 172.72 over 150 of the take's sweep poses at 80 frames each (12,000 frames held); 3 min held at
the sweep's last pose, at near_freecam_13 (the pose the take steps at) or at the first pose, and steps at each,
left it within 172.4-172.7; with the take's walkers and keep as well, 171.2-172.1 (walkers crossing it), no
drop per step. What they lacked was many views between steps: takelike:4 (63 fixed cameras a clip frame, a step
between) fell 1.0 -> 0.9883 -> 0.9855 -> 0.9863, and a real 10-clip-frame take of the 126 fixed cameras to 0.941.
find: each adaptation setting once in the visual settings table (NVE's min 0.01, max 85, mult 0.86) and the
three in a row in two blocks of the exe's data; write (all three 0 in the table and both blocks): takelike:5
held 1.0000-0.9999. The adapter does this since (eyelock.py, setting eye_lock).
Two of four fresh games faulted in RedLua (lua51.dll+0x5DDE, +0x5C83) within two minutes of the hold, with no
crowd or keep; with LuaJIT's compiler off (--jit-off) 0 of 2.
"""
import argparse
import json
import os
import struct
import sys
import time

import numpy as np
from PIL import Image

from capture import locations
from capture import paths as capture_paths
from ..adapter import GTAVEnhancedAdapter
from ...common import mem

NAMES = {"min": "Adaptation.min.step.size", "max": "Adaptation.max.step.size", "mult": "Adaptation.step.size.mult",
         "threshold": "Adaptation.threshold", "sun": "Adaptation.sun.exposure.tweak"}


def joaat(s):
    h = 0
    for c in s.lower().encode():
        h = (h + c) & 0xFFFFFFFF
        h = (h + (h << 10)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF
    h ^= h >> 11
    return (h + (h << 15)) & 0xFFFFFFFF


def luma(path):
    a = np.asarray(Image.open(path).convert("RGB"), dtype=np.float32)
    return float((a @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)).mean())


def scan_u32(proc, values, chunk=64 << 20, image=None):
    """Every 4-aligned place in writable memory holding one of `values` (u32), with the 16 bytes after it."""
    want = np.array(sorted(values), dtype=np.uint32)
    hits = []
    for rb, rs, prot, kind in proc.regions(writable_only=True):
        if image and not (image[0] <= rb < image[0] + image[1]):
            continue
        for off in range(0, rs, chunk):
            raw = proc.read(rb + off, min(chunk, rs - off))
            if not raw:
                break
            a = np.frombuffer(raw[: len(raw) - len(raw) % 4], dtype=np.uint32)
            for i in np.flatnonzero(np.isin(a, want)):
                addr = rb + off + 4 * int(i)
                tail = raw[4 * int(i) + 4: 4 * int(i) + 20]
                hits.append((addr, int(a[i]), tail, kind))
    return hits


def scan_f32(proc, value, image):
    found = []
    for rb, rs, prot, _ in proc.regions(writable_only=True):
        if rb + rs <= image[0] or rb >= image[0] + image[1]:
            continue
        raw = proc.read(rb, rs)
        if raw:
            f = np.frombuffer(raw[: len(raw) - len(raw) % 4], dtype=np.float32)
            found += [rb + 4 * int(i) for i in np.flatnonzero(f == np.float32(value))]
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--take", required=True)
    ap.add_argument("--locations", default=capture_paths.LOCATIONS)
    ap.add_argument("--target", default="near_freecam_12_000")
    ap.add_argument("--sweep", default="near_sweep_wide_t000")
    ap.add_argument("--poses", type=int, default=150)
    ap.add_argument("--settle", type=int, default=80)
    ap.add_argument("--back", type=int, default=2000)
    ap.add_argument("--phases", default="sweep,find,write,sweep")
    ap.add_argument("--write", default="mult=0,min=0,max=0")
    ap.add_argument("--population", action="store_true", help="the take's walkers and keep (the adapter's defaults), not none")
    ap.add_argument("--jit-off", action="store_true", help="LuaJIT's compiler off (jit.off, jit.flush) as the session opens")
    a = ap.parse_args(argv)
    out = os.path.join(capture_paths.OUT, "probes", "gtave_adaptation", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out)
    take = json.load(open(os.path.join(a.take, "take.json"), encoding="utf-8"))
    shots = json.load(open(os.path.join(a.take, "shots.json"), encoding="utf-8"))
    frame1 = shots["steps"][0]["shots"]
    target = next(s for s in frame1 if s["name"].endswith(a.target))
    sweep = [s for s in frame1 if a.sweep in s["name"]]
    step = max(1, len(sweep) // a.poses)
    sweep = sweep[::step][: a.poses]
    loc = locations.get(a.locations, take["location"]["id"])
    rep = {"take": a.take, "location": loc["id"], "target": target["name"], "sweep": a.sweep, "poses": len(sweep),
           "settle": a.settle, "phases": []}
    ad = GTAVEnhancedAdapter(None if a.population else {"crowd": 0, "keep_radius": 0.0})
    n = [0]
    found = {}
    written = []

    def save():
        with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1)

    def shot(label):
        n[0] += 1
        p = os.path.join(out, "%03d_%s.bmp" % (n[0], label))
        ad.set_camera(target)
        ad.capture(p, a.settle)
        v = round(luma(p), 3)
        Image.open(p).resize((480, 270)).save(p[:-4] + ".png")
        os.remove(p)
        return v

    try:
        ad.ensure_ready(restart=True)
        ad.open()
        if a.jit_off:
            with open(os.path.join(ad.exchange, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
                f.write("return function(ctx, native)\nif jit then jit.off() jit.flush() return tostring(jit.status()) end\nreturn 'no jit'\nend\n")
            rep["jit_off"] = ad.sess.cmd("eval").get("r1")
            print("jit:", rep["jit_off"], flush=True)
        ad.go_to(loc["position"], loc["facing_deg"])
        clock = (take.get("settings") or {}).get("clock")
        if clock:
            ad.set_clock(clock)
        ad.hide_subject(True)
        ad.begin_frozen(frame1[0])
        for ph in a.phases.split(","):
            row = {"phase": ph}
            if ph == "sweep":
                row["before"] = shot("before")
                t0 = time.time()
                for s in sweep:
                    ad.set_camera(s)
                    ad.wait_frames(a.settle)
                row["sweep_s"] = round(time.time() - t0, 1)
                row["after"] = shot("after")
                ad.set_camera(target)
                for _ in range(a.back // 500):
                    ad.sess.cmd("wait", 500, timeout=120)
                row["back"] = shot("back")
                row["written"] = list(written)
            elif ph.startswith("steps:"):
                # steps:<camera of clip frame 1, or first>:<n>: n time steps of 1/30 s with the camera at that pose,
                # the target captured (held) after each: the view a step renders is what the eye adapts to
                _, cam, k = ph.split(":")
                pose = frame1[0] if cam == "first" else next(s for s in frame1 if s["name"].endswith(cam))
                row["pose"] = pose["name"]
                row["after_step"] = []
                for _ in range(int(k)):
                    ad.set_camera(pose)
                    ad.wait_frames(a.settle)
                    ad.advance(1 / 30)
                    row["after_step"].append(shot("step"))
            elif ph.startswith("takelike:"):
                # takelike:<n>: n clip frames as a take films them: every other fixed camera of clip frame 1 (freecam,
                # temporal) shot in the take's order, then one step of 1/30 s; each frame's brightness against the
                # first frame of this phase, camera by camera
                n_frames = int(ph.split(":")[1])
                cams = [s for s in frame1 if "freecam" in s["name"] or "temporal" in s["name"]][::2]
                row["cameras"] = len(cams)
                base, row["ratio"], row["within"] = {}, [], []
                for fi in range(n_frames):
                    vals = []
                    for s in cams:
                        n[0] += 1
                        p = os.path.join(out, "%04d_tl.bmp" % n[0])
                        ad.set_camera(s)
                        ad.capture(p, a.settle)
                        v = luma(p)
                        os.remove(p)
                        base.setdefault(s["name"], v)
                        vals.append(v / base[s["name"]])
                    row["ratio"].append(round(sum(vals) / len(vals), 4))
                    row["within"].append([round(sum(vals[:8]) / 8, 4), round(sum(vals[-8:]) / 8, 4)])
                    print("takelike frame %d: %.4f (first 8 %.4f, last 8 %.4f)" % (fi + 1, row["ratio"][-1], *row["within"][-1]), flush=True)
                    if fi < n_frames - 1:
                        ad.advance(1 / 30)
            elif ph.startswith("dwell:"):
                # dwell:<camera or first>:<seconds>: the camera held at that pose for that many real seconds in the
                # held world (a take's clip frame lasts minutes, its sweep half an hour), the target after it
                _, cam, sec = ph.split(":")
                pose = frame1[0] if cam == "first" else next(s for s in frame1 if s["name"].endswith(cam))
                row["pose"] = pose["name"]
                ad.set_camera(pose)
                t0 = time.time()
                while time.time() - t0 < float(sec):
                    ad.sess.cmd("wait", 300, timeout=120)
                row["dwell_s"] = round(time.time() - t0, 1)
                row["after"] = shot("dwell")
            elif ph == "find":
                proc = mem.Process(mem.find_pid(ad.edition.exe), write=True)
                image = proc.module(ad.edition.exe)
                hashes = {joaat(v): k for k, v in NAMES.items()}
                t0 = time.time()
                hits = scan_u32(proc, hashes)
                row["scan_s"] = round(time.time() - t0, 1)
                row["hash_hits"] = []
                vals = {}
                for addr, h, tail, kind in hits[:200]:
                    fl = struct.unpack("<4f", tail) if len(tail) == 16 else ()
                    row["hash_hits"].append({"name": hashes[h], "addr": hex(addr), "kind": kind,
                                             "next_f32": [round(x, 5) for x in fl]})
                    if fl:
                        vals.setdefault(hashes[h], []).append(round(fl[0], 5))
                row["values"] = vals
                # each value most often found right after its hash: those places, and the same float in the exe's
                # writable pages (where code reads live copies), are the candidates
                for k, vs in vals.items():
                    v = max(set(vs), key=vs.count)
                    table = [int(h["addr"], 16) + 4 for h in row["hash_hits"] if h["name"] == k and h["next_f32"][:1] == [v]]
                    places = [] if v == 0.0 else scan_f32(proc, v, image)
                    found[k] = {"value": v, "places": sorted(set(table) | set(places))[:40],
                                "table": [hex(x) for x in table], "image": [hex(x) for x in places][:40]}
                row["found"] = {k: {x: f[x] for x in ("value", "table", "image")} for k, f in found.items()}
                # live copies: the maximum and the multiplier side by side in the exe's data (two such pairs in Enhanced
                # 1.0.1158, 2026-12-06); the floats around each pair dumped, the minimum taken if it is within 16 bytes
                pairs = []
                if "max" in found and "mult" in found:
                    mults = {int(x, 16) for x in found["mult"]["image"]}
                    for m in (int(x, 16) for x in found["max"]["image"]):
                        if m + 4 in mults:
                            around = struct.unpack("<16f", proc.read(m - 32, 64))
                            near_min = [m - 32 + 4 * i for i, x in enumerate(around)
                                        if abs(x - found.get("min", {}).get("value", -1)) < 1e-6 and abs(m - 32 + 4 * i - m) <= 16]
                            pairs.append({"max": m, "mult": m + 4, "min": near_min[:1],
                                          "around": [round(x, 5) for x in around]})
                row["pairs"] = [dict(p, max=hex(p["max"]), mult=hex(p["mult"]), min=[hex(x) for x in p["min"]]) for p in pairs]
                found["_pairs"] = pairs
                ad._adapt_proc = proc
            elif ph == "write":
                proc = getattr(ad, "_adapt_proc", None)
                for kv in a.write.split(","):
                    k, v = kv.split("=")
                    f = found.get(k)
                    if not f or proc is None:
                        continue
                    # only the table's entry and the live pairs, never every float of the same value in the exe
                    targets = [int(x, 16) for x in f["table"]]
                    for pr in found.get("_pairs", []):
                        targets += pr[k] if k == "min" else ([pr[k]] if k in ("max", "mult") else [])
                    for addr in targets:
                        old = struct.unpack("<f", proc.read(addr, 4))[0]
                        proc.write(addr, struct.pack("<f", float(v)))
                        written.append({"name": k, "addr": hex(addr), "old": old, "new": float(v)})
                row["written"] = list(written)
            rep["phases"].append(row)
            print(json.dumps({x: row[x] for x in row if x not in ("hash_hits",)})[:1500], flush=True)
            save()
    finally:
        proc = getattr(ad, "_adapt_proc", None)
        for w in reversed(written):
            try:
                proc.write(int(w["addr"], 16), struct.pack("<f", w["old"]))
            except Exception:                   # noqa: BLE001
                pass
        try:
            ad.end_frozen()
            ad.hide_subject(False)
        finally:
            ad.close()
        save()
    print("report:", os.path.join(out, "report.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
