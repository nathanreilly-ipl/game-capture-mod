"""Where a take's frame is: the file its capture log names, or, in a take sent for QC (docs/QC_LOOP.md),
the same name as JPEG or PNG. Game-agnostic; used by the tools that read frames through
capture_log.jsonl, so they run on a QC round's data as well as on the capturing machine's takes.
"""
import json
import os

EXTS = (".jpg", ".jpeg", ".png", ".bmp")


def _strip(camera):
    return camera[2:] if camera[:2] in ("H_", "V_") else camera


def logged(take):
    """The take's capture_log.jsonl entries, plus, for a shot that several cameras share (the same pose and
    field of view at one clip frame: an ST-DM rig's moving camera starts at temporal camera 00's pose), a
    copy of its entry under each other camera's name (t<frame>_<camera>_<pose index>), marked shared_from
    with the logged name. The packager already gives the shot to every camera; with this a tool that
    groups a take's frames by camera finds them all (QC witcher3-045: the moving camera seemed to have no
    clip frame 1)."""
    with open(os.path.join(take, "capture_log.jsonl"), encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    alias = {}
    try:
        with open(os.path.join(take, "shots.json"), encoding="utf-8") as f:
            listed = json.load(f)
    except (OSError, ValueError):
        listed = {}
    for st in listed.get("steps") or []:
        for shot in st.get("shots") or []:
            names = []
            for u in shot.get("uses") or []:
                n = "t%03d_%s_%03d" % (int(shot["frame"]), _strip(u["camera"]), int(u.get("pose_index") or 0))
                if n != shot.get("name") and n not in names:
                    names.append(n)
            if names:
                alias[shot.get("name")] = names
    out = []
    for r in rows:
        out.append(r)
        for n in alias.get(r.get("name"), ()):
            out.append(dict(r, name=n, shared_from=r["name"]))
    return out


def frame_file(take, logged):
    """The path of a logged frame ("raw/t001_near_moving_000.bmp"), or None if no version of it is
    there (a QC round sends a subset of a near sweep's poses)."""
    p = os.path.join(take, logged)
    if os.path.exists(p):
        return p
    stem = os.path.splitext(p)[0]
    for ext in EXTS:
        if os.path.exists(stem + ext):
            return stem + ext
    return None
