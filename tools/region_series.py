"""One region of one camera through a take's clip frames: its mean brightness (and red, green, blue) per clip
frame, the step into each clip frame, the largest steps, and a strip of the crops over every clip frame.
Game-agnostic; reads frames through capture_log.jsonl (tools/take_frames.py), so it runs on a QC round's data
as on the capturing machine's takes. Asked for by the QC reviewers (cyberpunk round 10): to follow a board, an
awning or a bush through a clip without writing a script.

    uv run --project . python tools/region_series.py <take folder> <camera substring> <x,y,w,h> [--out DIR]
        [--dark 40]

x, y, w, h are fractions of the frame (as temporal_flicker's pop and glitch boxes). Prints one JSON line:
per clip frame [clip frame, mean, red, green, blue, share of pixels darker than --dark]; steps (each clip
frame against the one before); the 3 largest steps. With --out, writes <camera>_region_strip.jpg: the crops in
clip-frame order, numbered, 10 to a row.
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from take_frames import frame_file, logged  # noqa: E402


def shots(take, cam):
    by = {}
    for e in logged(take):
        if not e.get("accepted"):
            continue
        head, rest = e["name"].split("_", 1)
        if cam not in rest.rsplit("_", 1)[0]:
            continue
        p = frame_file(take, e["file"])
        if p:
            by.setdefault(int(head[1:]), p)
    return sorted(by.items())


def main(argv):
    out = argv[argv.index("--out") + 1] if "--out" in argv else None
    dark = float(argv[argv.index("--dark") + 1]) if "--dark" in argv else 40.0
    skip = {i + 1 for i, a in enumerate(argv) if a in ("--out", "--dark")}
    pos = [a for i, a in enumerate(argv) if not a.startswith("--") and i not in skip]
    if len(pos) != 3:
        print(__doc__)
        return 2
    take, cam, box = pos
    x, y, w, h = (float(v) for v in box.split(","))
    rows, crops = [], []
    for fr, p in shots(take, cam):
        im = Image.open(p).convert("RGB")
        W, H = im.size
        c = im.crop((int(x * W), int(y * H), int((x + w) * W), int((y + h) * H)))
        a = np.asarray(c, dtype=np.float32)
        g = a.mean(axis=2)
        rows.append([fr, round(float(g.mean()), 2)] + [round(float(a[..., k].mean()), 2) for k in range(3)]
                    + [round(float((g < dark).mean()), 4)])
        crops.append((fr, c))
    if not rows:
        print("no frames of a camera matching %r in %s" % (cam, take))
        return 1
    steps = [[rows[i][0], round(rows[i][1] - rows[i - 1][1], 2)] for i in range(1, len(rows))]
    print(json.dumps({"take": take, "camera": cam, "box": [x, y, w, h], "columns": ["clip_frame", "mean", "red", "green",
                      "blue", "dark_share"], "frames": rows, "steps": steps,
                      "largest_steps": sorted(steps, key=lambda s: -abs(s[1]))[:3]}))
    if out:
        os.makedirs(out, exist_ok=True)
        cw, ch = crops[0][1].size
        scale = min(1.0, 240.0 / max(cw, ch))
        tw, th = max(1, int(cw * scale)), max(1, int(ch * scale))
        cols = 10
        sheet = Image.new("RGB", (tw * cols, th * ((len(crops) + cols - 1) // cols)))
        for i, (fr, c) in enumerate(crops):
            t = c.resize((tw, th))
            ImageDraw.Draw(t).text((3, 3), str(fr), fill=(255, 255, 0))
            sheet.paste(t, ((i % cols) * tw, (i // cols) * th))
        sheet.save(os.path.join(out, "%s_region_strip.jpg" % cam.replace("/", "_")), quality=90)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
