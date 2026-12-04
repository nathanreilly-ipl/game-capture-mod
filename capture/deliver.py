"""Deliver an accepted game capture to the STDM Data Hub ("Game captures" page) as a multirig delivery, with
MyProjectSynthetic's own layout and ship code (Nathan, 2026-12-04: a separate Game captures section on the hub,
accepted captures copied into s3://data-synthetic-eu, a converter written for them).

    capture deliver <game> <capture id>             lay out, verify, depth previews, tar; nothing uploaded
    capture deliver <game> <capture id> --upload    the same, then shipped to the hub's batch prefix
    capture deliver --take <take dir> --test [--upload]   a capture not accepted (yet), under _test/ only

The contract (MyProjectSynthetic .claude/skills/multirig-ship, section 1): per capture, under
<prefix>/<batch>/<hash>/, <hash>.tar (one uncompressed tar of delivery/, every member a regular file),
<hash>.combo.json, preview_*.mp4, <hash>.depthprev.tar. The hub's publisher (kelvin.cai@cw-eu/frontdesk, on
the EU cluster) publishes from there into the hub page _general/stdm_data_hub/game_captures as set
ue_multirig_beta_game_captures; it publishes from S3 only.

What is ours and what is theirs. Ours: a production-shaped multirig_plan.json, written from the take's camrig/v1
rig (rigs/multirig.py emits multirig's own groups, slots and per-camera records in each camera's meta): group
stdm_<O>_<near|far>, kind temporal / moving / freecam / st56 / cw345elev / insideout345 / v345[fov70][tN], time
{play | freeze, ...}, c2w in multirig's CV world (c2w_cv = D4 c2w_rig, D4 = diag(1, -1, -1, 1)), the stand-in
subject box in UE centimetres (UE_cm = 100 (-z, x, y) of the rig), floor at 0; the combo json (no 4DGS actor:
splat_asset is game_capture/<location id>, spawned at the rig origin); the hash. Theirs, read from the
repository's git objects at MPS_COMMIT (nothing imported from the checkout, nothing vendored):
layout_multirig.py (the delivery/ tree and verify.json: every camera's frames and video against the plan, poses
within 1 cm and 0.05 degrees), site/precompute_depth_previews.py, ship_multirig.py's ship_combo (its gates: verify
pass, the previews previews.json expects, the combo json, tar == delivery/, the batch marker, every upload HEAD-ed
back). Its S3 class runs the aws CLI here (no boto3 in this environment); ours only adds --storage-class
STANDARD_IA, which data-synthetic-eu requires since 2026-12-04 13:10 UTC.

The combo dir out/deliver/<batch>/<hash>/ holds images/<SYN label> (links into the take's package/), the
package's render_metadata.json, the plan, the previews of the take's multirig_qc/ (made when the take was packaged)
and delivery/ (hard links); out/deliver/<batch>/combos/<hash>.json is the combo json. The tar is built in the
node's temporary folder and removed after the upload.

Not in a game capture, so not in its delivery: depth (depth.mkv, depth.json, window_mask.npz: the hub shows no
depth layers; <hash>.depthprev.tar is empty), people (no 4DGS actor, fullbody or face rigs, so the previews are
single + stdm + spatial), the UE level (map_path is the game's name).
"""
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np

from . import paths

MPS_REPO = os.environ.get("MULTIRIG_REPO") or os.path.join(os.path.expanduser("~"), "projects", "MyProjectSynthetic")
MPS_COMMIT = "3bd63bf6c"     # origin/main, 2026-12-04: the publisher's tools at the time of the first delivery
TOOLS = "Plugins/SyntheticDataToolkit/Scripts/multirig"
TOOL_FILES = ("layout_multirig.py", "ship_multirig.py", "site/precompute_depth_previews.py", "site/depth_preview.py")
BUCKET = "data-synthetic-eu"
OWNER = os.environ.get("CAPTURE_DELIVER_OWNER") or os.environ.get("USER") or "capture"
PREFIX = "s3://%s/multirig_ue_beta/%s" % (BUCKET, OWNER)          # the hub's beta deliveries, per owner
TEST_PREFIX = "s3://%s/_test/%s/game_captures" % (BUCKET, OWNER)   # multirig-ship rule 4: tests under _test/ only
SET = "ue_multirig_beta_game_captures"
ENDPOINT = "https://cwobject.com"
STORAGE_CLASS = "STANDARD_IA"
ROOT = os.path.join(paths.OUT, "deliver")
D4 = np.diag([1.0, -1.0, -1.0, 1.0])
ORIENT = {"H": "horizontal", "V": "vertical"}


# --- MyProjectSynthetic's tools, at the pinned commit ------------------------------------------------------
def tools(commit=MPS_COMMIT, repo=MPS_REPO):
    """The tool files at the commit, written once into out/deliver/_tools/<commit>/ (git show, no checkout)."""
    d = os.path.join(ROOT, "_tools", commit)
    if all(os.path.exists(os.path.join(d, f)) for f in TOOL_FILES):
        return d
    for f in TOOL_FILES:
        text = subprocess.run(["git", "-C", repo, "show", "%s:%s/%s" % (commit, TOOLS, f)], check=True,
                              capture_output=True).stdout
        p = os.path.join(d, f)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(text)
    return d


def _ship_module(tool_dir):
    import importlib.util
    spec = importlib.util.spec_from_file_location("ship_multirig_%s" % MPS_COMMIT, os.path.join(tool_dir, "ship_multirig.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _s3(ship):
    """ship_multirig's S3 through the aws CLI, every upload with the bucket's storage class."""
    class S3(ship.S3):
        def __init__(self, endpoint):
            self.endpoint, self.client = endpoint, None

        def upload(self, path, bucket, key):
            r = self._cli(["s3", "cp", path, "s3://%s/%s" % (bucket, key), "--only-show-errors",
                           "--storage-class", STORAGE_CLASS])
            return "" if r.returncode == 0 else r.stderr.strip()[:300]
    return S3(ENDPOINT)


# --- the plan, the combo json, the hash --------------------------------------------------------------------
def hash_of(job_id):
    """gc + 8 digits from the take's job id: stable (a capture delivered again keeps its hash) and digits-bearing
    (the tree builder's gid is int(digits of the hash))."""
    return "gc%08d" % (int(hashlib.sha1(job_id.encode()).hexdigest()[:12], 16) % 10 ** 8)


def _kind_time(cam):
    """multirig's (kind, time) for a rig camera (rigs/multirig.py's names and meta)."""
    m, t = cam.get("meta") or {}, cam["time"]
    play = [int(t["first"]), int(t["last"])] if t.get("mode") == "play" else None
    k = cam["kind"]
    if k == "temporal":
        return "temporal", {"play": play, "spatial_ring_index": m.get("ring_slot"), "sampling": m.get("sampling", "uniform")}
    if k == "freecam":
        return "freecam", {"play": play, "free_view": m.get("free_view") or {}}
    if k == "moving":
        return "moving", {"play": play, **{x: m.get(x) for x in ("pattern", "azimuth_span_deg", "elevation_span_deg", "room")
                                            if m.get(x) is not None}}
    if k == "spacetime":
        return "st56", {"play": play, "spacetime": m.get("spacetime")}
    if k == "sweep":
        v = m.get("variant") or "v345"
        tt = {"freeze": int(t["frame"]), "spatial_moment": m.get("spatial_moment", "t0"), "spatial_t": int(m.get("spatial_t") or 0)}
        if v == "cw345elev":
            tt["elevation"] = m.get("elevation")
        if v == "insideout345":
            tt["inside_out"] = m.get("inside_out")
        return v, tt
    raise SystemExit("%s: a camera kind the hub has no place for (%s)" % (cam["name"], k))


def plan(rig, h, captured):
    """The production-shaped multirig_plan.json of a take's rig, for the cameras the take captured (labels)."""
    rec = rig["record"]
    st = dict(rec.get("stdm") or {})
    cams, groups = [], set()
    for c in rig["cameras"]:
        label = (c.get("meta") or {}).get("production_label")
        if not label or label not in captured:
            continue
        o, dist = c["name"].split("_")[:2]                     # H_near_temporal_00 -> H, near
        kind, t = _kind_time(c)
        groups.add("stdm_%s_%s" % (o, dist))
        cams.append({"label": label, "group": "stdm_%s_%s" % (o, dist), "kind": kind, "w": int(c["w"]), "h": int(c["h"]),
                     "fl_x": float(c["fx"]), "fl_y": float(c["fy"]), "cx": float(c["cx"]), "cy": float(c["cy"]),
                     "vfov_deg": float(c["vfov_deg"]), "time": t,
                     "c2w": [(D4 @ np.asarray(m, float)).tolist() for m in c["c2w"]], "rig_name": c["name"]})
    if not any(c["kind"] == "temporal" and c["label"].endswith("_00") for c in cams):
        raise SystemExit("the take has no temporal view 00: the hub's poster and STDM tree need it")
    ts = st.get("temporal_slots")
    if ts and not any(c["kind"] == "temporal" and (c["time"].get("sampling") == "random") for c in cams):
        st["temporal_slots"] = dict(ts, random=[])           # freecam took the random temporal views' place
    sub = rec.get("subject") or {}
    r_cm, h_cm = 100.0 * float(sub.get("radius_m") or 0.5), 100.0 * float(sub.get("height_m") or 1.8)
    sizes = sorted({(c["group"], c["w"], c["h"]) for c in cams})
    return {"schema": "multirig_plan/v1", "combo": h, "seed": rig.get("seed") or rec.get("seed"),
            "fps": float(rig.get("fps") or 30.0), "clip_frames": rig.get("clip_frames"),
            "frame": {"convention": "opencv_c2w", "world": "CV world: metres, Y down, p_cv = (Y_ue, -Z_ue, X_ue) / 100",
                      "up": [0.0, -1.0, 0.0], "rig": rec.get("frame")},
            "center_cv": rec.get("center_cv") or [0.0, -h_cm / 200.0, 0.0],
            "subjects": [{"bbox_lo_ue_cm": [-r_cm, -r_cm, 0.0], "bbox_hi_ue_cm": [r_cm, r_cm, h_cm], "floor_z_ue_cm": 0.0,
                          "note": "the stand-in subject box (no person: a game location)"}],
            "floor_z_ue_cm": 0.0, "actor_height_m": h_cm / 100.0, "centre": rec.get("centre"),
            "group_radius_m": rec.get("group_radius_m"), "scene_rule": rec.get("scene_rule"),
            "room_grid": rec.get("room_grid"), "clearance": rec.get("clearance"),
            "stdm": st, "stdm_ultra": rec.get("stdm_ultra"),
            "jobs": [{"group": g, "resolution": [w, hh]} for g, w, hh in sizes],
            "render_state": {"dgs_depth": False, "note": "a game capture: no depth"},
            "cameras": cams, "source": "capture_mod: game capture, rig %s" % rig.get("rig")}


def combo_json(h, take, rig, n_frames):
    loc = take["location"]
    sub = (rig.get("record") or {}).get("subject") or {}
    return {"hash": h, "subject_type": "game_capture", "splat_asset": "game_capture/%s" % loc["id"],
            "map_path": take["game"], "actor_name": "", "spawn_location_cm": [0.0, 0.0, 0.0], "spawn_yaw_deg": 0.0,
            "floor_z_cm": 0.0, "global_seed": rig.get("seed"), "combo_seed": rig.get("seed"),
            "frame_range": [0, n_frames], "scene_tag": take["game"], "placement_id": loc["id"],
            "position_source": "game_capture", "group_radius_m": (rig.get("record") or {}).get("group_radius_m"),
            "group_height_m": sub.get("height_m"), "crowd": {"count": 0, "members": []},
            "game_capture": {"game": take["game"], "location": loc, "job_id": take.get("job_id"),
                             "world_state_id": take.get("world_state_id"), "commit": take.get("commit"),
                             "rig": take.get("rig"), "rig_version": (take.get("rig_source") or {}).get("version"),
                             "note": "captured inside the running game (capture_mod); no 4DGS actor: the rig "
                                     "stands at the location, spawn = the rig origin"}}


# --- one capture -------------------------------------------------------------------------------------------
def _link(src, dst):
    if os.path.lexists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def prepare(take_dir, batch, h=None):
    """The combo dir: images/ links, render_metadata.json, the plan, the previews, delivery/ by layout_multirig.
    Returns (combo dir, combo json path, verify)."""
    take_dir = os.path.abspath(take_dir)
    take = json.load(open(os.path.join(take_dir, "take.json")))
    pkg, stage = os.path.join(take_dir, "package"), os.path.join(take_dir, "multirig_qc")
    if take.get("rig") != "multirig":
        raise SystemExit("%s: a %s take; the hub takes multirig takes only" % (take_dir, take.get("rig")))
    if not os.path.exists(os.path.join(pkg, "render_metadata.json")):
        raise SystemExit("%s: not packaged (capture package)" % take_dir)
    if not os.path.exists(os.path.join(stage, "previews.json")):
        raise SystemExit("%s: no multirig_qc/previews.json (the provider's qc makes the previews when it packages)" % take_dir)
    rig = json.load(open(take["rig_file"]))
    h = h or hash_of(take["job_id"])
    bdir = os.path.join(ROOT, batch)
    cdir = os.path.join(bdir, h)
    if os.path.exists(cdir):
        shutil.rmtree(cdir)
    os.makedirs(os.path.join(cdir, "images"))
    captured = sorted(d for d in os.listdir(pkg) if d.startswith("SYN_") and os.path.isdir(os.path.join(pkg, d)))
    for lab in captured:
        os.symlink(os.path.join(pkg, lab), os.path.join(cdir, "images", lab))
    shutil.copy2(os.path.join(pkg, "render_metadata.json"), os.path.join(cdir, "render_metadata.json"))
    pl = plan(rig, h, set(captured))
    with open(os.path.join(cdir, "multirig_plan.json"), "w") as fh:
        json.dump(pl, fh, indent=1)
    missing = sorted(set(captured) - {c["label"] for c in pl["cameras"]})
    if missing:
        raise SystemExit("cameras in the package the rig does not name: %s" % ", ".join(missing))
    prev = json.load(open(os.path.join(stage, "previews.json")))
    for p in sorted(glob.glob(os.path.join(stage, "preview_*.mp4"))):
        _link(p, os.path.join(cdir, os.path.basename(p)))
    with open(os.path.join(cdir, "previews.json"), "w") as fh:
        json.dump(prev, fh, indent=1)
    td = tools()
    r = subprocess.run([sys.executable, os.path.join(td, "layout_multirig.py"), cdir], capture_output=True, text=True)
    with open(os.path.join(cdir, "layout.log"), "w") as fh:
        fh.write(r.stdout + r.stderr)
    verify = json.load(open(os.path.join(cdir, "delivery", "verify.json"))) \
        if os.path.exists(os.path.join(cdir, "delivery", "verify.json")) else {"pass": False, "problems": [r.stderr[-2000:]]}
    os.makedirs(os.path.join(bdir, "combos"), exist_ok=True)
    cj = os.path.join(bdir, "combos", h + ".json")
    n = int(((pl.get("stdm") or {}).get("window") or [1, rig.get("clip_frames") or 0])[1])
    with open(cj, "w") as fh:
        json.dump(combo_json(h, take, rig, n), fh, indent=1)
    return cdir, cj, verify


def depth_previews(cdir, h):
    """<hash>.depthprev.tar by the site's own code (empty: a game capture has no depth.mkv)."""
    td = tools()
    with tempfile.TemporaryDirectory(prefix="depthprev_") as tmp:
        r = subprocess.run([sys.executable, os.path.join(td, "site", "precompute_depth_previews.py"),
                            os.path.join(cdir, "delivery"), tmp, "--tar", os.path.join(cdir, h + ".depthprev.tar")],
                           capture_output=True, text=True)
    with open(os.path.join(cdir, "depthprev.log"), "w") as fh:
        fh.write(r.stdout + r.stderr)
    p = os.path.join(cdir, h + ".depthprev.tar")
    return p if os.path.exists(p) else None, r.returncode


def deliver(take_dir, batch, test=False, upload=False, decision=None):
    """Lay out, verify and (upload) one capture; returns ship_combo's record plus ours."""
    cdir, cj, verify = prepare(take_dir, batch)
    h = os.path.basename(cdir)
    dp, rc = depth_previews(cdir, h)
    prefix = "%s/%s" % (TEST_PREFIX if test else PREFIX, batch)
    ship = _ship_module(tools())
    t0 = time.time()
    out = ship.ship_combo(cdir, prefix, combo_json=cj, endpoint=ENDPOINT, tmp=tempfile.gettempdir(),
                          dry_run=not upload, s3=_s3(ship) if upload else None)
    out.update({"take": os.path.abspath(take_dir), "batch": batch, "test": bool(test), "set": SET,
                "verify": {k: verify.get(k) for k in ("pass", "cameras", "ok", "max_pos_err_cm", "max_fwd_err_deg",
                                                      "max_up_err_deg", "max_fl_err_px")},
                "problems": (verify.get("problems") or [])[:10], "depthprev": bool(dp), "depthprev_rc": rc,
                "seconds": round(time.time() - t0, 1), "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "mps_commit": MPS_COMMIT, "decision": decision})
    with open(os.path.join(ROOT, batch, "deliveries.jsonl"), "a") as fh:
        fh.write(json.dumps(out) + "\n")
    return out


# --- CLI ---------------------------------------------------------------------------------------------------
def add_parser(sub):
    s = sub.add_parser("deliver", help="an accepted capture to the STDM Data Hub's Game captures page (multirig delivery)")
    s.add_argument("game", nargs="?")
    s.add_argument("capture", nargs="?", help="a capture id (capture qc captures list)")
    s.add_argument("--take", help="a take dir instead of a capture id (with --test only, unless accepted)")
    s.add_argument("--batch", default=None, help="the S3 batch dir (default gc_<today>)")
    s.add_argument("--test", action="store_true", help="under %s/<batch>/ (multirig-ship rule 4)" % TEST_PREFIX)
    s.add_argument("--upload", action="store_true", help="ship it (default: lay out, verify and tar only, nothing uploaded)")
    s.set_defaults(fn=lambda a: sys.exit(cmd(a)))


def cmd(a):
    from . import qc_captures
    batch = a.batch or time.strftime("gc_%Y%m%d")
    decision = None
    if a.capture:
        e = qc_captures.get(a.game, a.capture)
        decision = (e.get("decision") or {}).get("action")
        take_dir = e["take_dir"]
    elif a.take:
        take_dir = a.take
    else:
        raise SystemExit("name a capture (game and capture id) or --take")
    if decision != "accept" and not a.test:
        raise SystemExit("only accepted captures go to the hub (decision: %s); --test ships it under _test/" % decision)
    out = deliver(take_dir, batch, test=a.test, upload=a.upload, decision=decision)
    print(json.dumps({k: out.get(k) for k in ("hash", "shipped", "reason", "prefix", "verify", "problems", "objects",
                                              "previews", "depthprev")}, indent=1))
    if a.capture and out.get("shipped") and not a.test:
        with qc_captures._ledger(a.game) as led:
            led["captures"][a.capture]["delivery"] = {"hash": out["hash"], "prefix": out["prefix"], "set": SET,
                                                      "at": out["at"]}
    return 0 if (out.get("shipped") or (not a.upload and out.get("dry_run"))) else 1
