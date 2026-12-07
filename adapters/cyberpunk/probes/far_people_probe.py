"""Are the far people a fixed camera lists drawn in every clip frame? (QC round 15, cyberpunk-082/093/095,
2026-12-07.) Per listed person 28-46 m from the lens and inside the picture: the box's crop, mean absolute
difference to the previous clip frame (levels of 255), the largest step against the median step. A person drawn
in one clip frame and not in the next is a step far above that person's others; walking is steady. Reads a take
folder and the listing that tools/npc_tracks.py --draw <camera> --tracks <all ids> prints (its per-frame lines):

    uv run --project . python tools/npc_tracks.py <take> --out <dir> --draw near_temporal_00 --tracks n:0,...,n:149 \
        --sheet-only > listing.txt
    uv run --project . python -m adapters.cyberpunk.probes.far_people_probe <take> near_temporal_00 listing.txt
"""
import os, sys, json, math, re, collections
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'tools'))
from take_frames import frame_file, _strip
from PIL import Image
import npc_tracks as nt
take, cam, txt = sys.argv[1:4]
want = collections.defaultdict(dict)
for l in open(txt):
    m = re.match(r'\s+\S+ clip frame +(\d+): (n:\d+) at .*?([\d.]+) m from the lens', l)
    if m and 28 <= float(m.group(3)) <= 46: want[m.group(2)][int(m.group(1))] = 1
rows, _ = nt.load(take); names = nt.keys_by_thing(rows)
shots = json.load(open(take + "/shots.json"))
files = {json.loads(l)["id"]: json.loads(l)["file"] for l in open(take + "/capture_log.jsonl") if json.loads(l).get("accepted")}
byf = {r["frame"]: r["things"] for r in rows}
crops = collections.defaultdict(dict)
for st in shots["steps"]:
    sh = next((s for s in st["shots"] if cam == s["name"].split("_", 1)[1].rsplit("_", 1)[0]), None)
    if not sh or sh["id"] not in files: continue
    im = np.asarray(Image.open(frame_file(take, files[sh["id"]])).convert("L"), float); H, W = im.shape
    pos = np.asarray(sh["pos"]); R, U, F = (np.asarray(sh[k]) for k in ("right", "up", "fwd"))
    foc = (H / 2) / math.tan(math.radians(sh["vfov_deg"] / 2)); fr = st["frame"]
    for th in byf.get(fr, []):
        nm = names.get((fr, tuple(round(float(v), 3) for v in th["center"])))
        if nm not in want: continue
        ax = np.asarray(th["axes"]); hf = np.asarray(th["half"]); c = np.asarray(th["center"])
        pts = []
        for sg in [(a, b, e) for a in (-1, 1) for b in (-1, 1) for e in (-1, 1)]:
            v = c + sum(s * hf[i] * ax[i] for i, s in enumerate(sg)) - pos; z = v @ F
            pts.append((W / 2 + (v @ R) / z * foc, H / 2 - (v @ U) / z * foc))
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x0, x1, y0, y1 = int(max(0, min(xs))), int(min(W, max(xs))), int(max(0, min(ys))), int(min(H, max(ys)))
        if x1 - x0 < 3 or y1 - y0 < 3: continue
        crops[nm][fr] = (x0, y0, x1, y1, im)
out = []
for nm, d in crops.items():
    frs = sorted(d); steps = []
    for a, b in zip(frs, frs[1:]):
        x0, y0, x1, y1, _ = d[b]   # the later box, the same window in both frames
        steps.append((b, float(np.abs(d[b][4][y0:y1, x0:x1] - d[a][4][y0:y1, x0:x1]).mean())))
    if not steps: continue
    v = [s for _, s in steps]; med = float(np.median(v)); mx = max(steps, key=lambda s: s[1])
    out.append((nm, mx[0], round(mx[1], 2), round(med, 2), round(mx[1] / max(med, 0.3), 1), d[frs[0]][2] - d[frs[0]][0]))
for o in sorted(out, key=lambda o: -o[4]): print(cam, "%s largest step into %d: %.2f levels, median %.2f, ratio %.1f, box %d px wide" % o)
