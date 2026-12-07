"""Far crowd people whose entity ids rotate between them from one time step to the next (QC round 18, cyberpunk-093):
reads a drawn_probe folder (people.jsonl, step_NN_on.bmp) and follows people by place instead of by entity id. A
'spot' is a chain of listed positions, each within --link metres of the one before in the previous step, whatever
entity holds it. Per spot it prints the entity ids holding it step by step, the appearance of each, and writes
spots.jpg: the spot's crop at every step (red label where the holder changed).

    uv run --project . python -m adapters.cyberpunk.probes.drawn_spots <drawn_probe folder> [--link 0.3]
"""
import argparse
import json
import math
import os
import sys
from collections import defaultdict

import numpy as np
from PIL import Image, ImageDraw


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--link", type=float, default=0.3)
    a = ap.parse_args(argv)
    rows = [json.loads(l) for l in open(os.path.join(a.folder, "people.jsonl"))]
    st = defaultdict(list)
    for r in rows:
        st[r["step"]].append(r)
    steps = sorted(st)
    # chains by place
    chains = [[r] for r in st[steps[0]]]
    for k in steps[1:]:
        free = list(st[k])
        for ch in chains:
            last = ch[-1]
            if last["step"] != k - 1 or not free:
                continue
            best = min(free, key=lambda r: math.dist(r["pos"], last["pos"]))
            if math.dist(best["pos"], last["pos"]) <= a.link:
                ch.append(best)
                free.remove(best)
        chains += [[r] for r in free]
    rot = []
    for ch in chains:
        ids = [r["id"] for r in ch]
        changes = sum(1 for x, y in zip(ids, ids[1:]) if x != y)
        if changes:
            rot.append((ch, changes))
    print("spots followed: %d; spots whose holder changes: %d" % (len(chains), len(rot)))
    for ch, n in rot:
        r = ch[-1]
        print("spot ending at (%.2f, %.2f, %.2f), lens %s m, steps %d-%d, holder changes %d:" % (
            r["pos"][0], r["pos"][1], r["pos"][2], r.get("lens_m"), ch[0]["step"], r["step"], n))
        print("   " + " ".join("%d:%s/%s" % (x["step"], x["id"][-6:-3], (x.get("appearance") or "?")[-18:]) for x in ch))
    pics = {k: Image.open(os.path.join(a.folder, "step_%02d_on.bmp" % k)).convert("RGB") for k in steps
            if os.path.exists(os.path.join(a.folder, "step_%02d_on.bmp" % k))}
    shown = [c for c, _ in rot if any(x.get("box") for x in c)]
    if shown:
        S = Image.new("RGB", (72 * len(steps), 124 * len(shown)))
        for j, ch in enumerate(shown):
            prev = None
            for x in ch:
                i = steps.index(x["step"])
                if x.get("box") and x["step"] in pics:
                    x0, y0, x1, y1 = x["box"]
                    pad = int((y1 - y0) * 0.5) + 8
                    c = pics[x["step"]].crop((x0 - pad, y0 - pad, x1 + pad, y1 + pad)).resize((72, 108))
                    S.paste(c, (i * 72, j * 124 + 16))
                ImageDraw.Draw(S).text((i * 72 + 2, j * 124 + 2), "s%d %s" % (x["step"], x["id"][-6:-3]),
                                       fill=(255, 60, 60) if prev and prev != x["id"] else (255, 255, 0))
                prev = x["id"]
        S.save(os.path.join(a.folder, "spots.jpg"), quality=88)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
