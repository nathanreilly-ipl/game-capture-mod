"""The take loop, against the Adapter interface.

    go to the location -> set the clock -> place the rig on the ground -> shot list
    -> hide the subject -> freeze -> for each clip frame: capture every shot, step 1/fps
    -> unfreeze -> show the subject

Every shot is checked twice: the adapter's health (focus, subject hidden, paused, ...)
and the picture itself (capture/checks.py). A failed shot gets adapter.recover() and is
captured again, but only while the frozen instant is unchanged (adapter.instant()); a
take whose instant moved cannot be continued and fails.

Moving things in the cameras (adapters with the "obstacles" capability, capture/obstacles.py):
at the start of the take, frozen at its first clip frame, anything holding a camera position of
this take is deleted; nothing is deleted after that. Before each clip frame's shots, a camera of
that frame inside or right against something raises Retake while fewer than retake_before of
the shots are captured (the worker starts the take again); after that the take is finished
and the shots are marked in the capture log and take.json.
"""
import json
import os
import shutil
import time
import uuid

import numpy as np

from . import obstacles
from .checks import PictureCheck
from .placement import Placement
from .shots import build, select_cameras, subset
from .util import now_iso, write_json


class TakeFailed(RuntimeError):
    pass


class Retake(RuntimeError):
    """The take must be captured again from the start (a camera ended up inside something)."""

    def __init__(self, reason, progress):
        super().__init__("%s (at %.0f%% of the shots)" % (reason, 100 * progress))
        self.reason, self.progress = reason, progress


DEFAULT_SETTINGS = {
    "clock": "12:00",        # time of day; None keeps the game's
    "last_frame": 0,         # 0 = every clip frame (a sample stops earlier)
    "sweep_stride": 1,       # keep every n-th pose of the frozen sweeps (samples)
    "cameras": None,         # rig camera name patterns to capture (None = all)
    "shot_attempts": 3,      # captures of one shot before the take fails
    "keep_raw": True,        # keep raw frames after packaging
    "obstacle_check": True,  # clear and check moving things in the cameras (adapter capability)
    "obstacle_margin": 0.15, # metres around a person/animal/vehicle box that count as inside
    "track_radius_m": 40.0,  # people, animals and vehicles listed per clip frame within this (npc_tracks.jsonl)
    "obstacle_front_m": None,  # ... and what stands this near in front of a camera, inside its view; None: the adapter's
                             # attribute obstacle_front_m, 0 by default (Cyberpunk 1.5: QC round 3, a walker filling a
                             # third of the frame at 1.0-1.5 m for a whole clip)
    "obstacle_clear_margin": 1.0,  # at the start of a take, what is this near a camera is deleted (where the game
                             # allows): someone a metre away walks into the lens within a second (QC round 1, GTA V)
    "retake_before": 2 / 3,  # a camera inside something before this share of shots: retake
    "max_retakes": 3,        # retakes of one job before it fails
    "qc": "flag",            # the rig provider's check of the package: flag (record), fail, off
    "adapter": {},           # passed to the adapter (e.g. settle ticks)
}


def code_version():
    """The repository's commit a take is made with, "+changes" when the working tree differs from it
    (for QC rounds, docs/QC_LOOP.md); None outside a git checkout."""
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        head = subprocess.run(["git", "-C", root, "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              timeout=10).stdout.strip()
        dirty = subprocess.run(["git", "-C", root, "status", "--porcelain", "--untracked-files=no"], capture_output=True,
                               text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return (head + ("+changes" if dirty else "")) or None


def merged_settings(settings):
    out = dict(DEFAULT_SETTINGS)
    out.update({k: v for k, v in (settings or {}).items() if v is not None or k == "clock"})
    return out


def run_take(adapter, job, rig, rig_path, take_dir, log=print):
    """Captures one take into take_dir. Returns take.json's content."""
    settings = merged_settings(job.get("settings"))
    location = job["location"]
    raw_dir = os.path.join(take_dir, "raw")
    os.makedirs(raw_dir, exist_ok=True)
    if os.listdir(raw_dir):
        raise TakeFailed(raw_dir + " is not empty")

    t_start = time.time()
    take = {
        "schema": "capture_take/v1",
        "job_id": job.get("id"), "game": adapter.name, "location": location,
        "rig_source": job.get("rig"), "rig_file": os.path.abspath(rig_path), "rig": rig.get("rig"),
        "settings": settings,
        # One id per run, never reused: no two runs share a world state until the adapter
        # can snapshot and restore it (BACKLOG.md: shot reuse).
        "world_state_id": uuid.uuid4().hex,
        "started": now_iso(), "status": "running", "commit": code_version(),
    }
    write_json(os.path.join(take_dir, "take.json"), take)

    log("going to %s" % location["id"])
    adapter.enter_place(location.get("place"))
    adapter.go_to(location["position"], location.get("facing_deg", 0.0))
    if settings.get("clock"):
        take["clock"] = adapter.set_clock(settings["clock"])
    origin = adapter.ground_point(location["position"])
    placement = Placement(origin, adapter.rig_rotation(location.get("facing_deg", 0.0)))
    shots = select_cameras(subset(build(rig, placement), settings["last_frame"], settings["sweep_stride"]),
                           settings.get("cameras"))
    write_json(os.path.join(take_dir, "shots.json"), shots, indent=None)
    total = shots["n_shots"]
    log("rig origin at %s; %d clip frames, %d shots, %d camera frames" % (
        ", ".join("%.3f" % v for v in origin), len(shots["steps"]), total, shots["n_camera_frames"]))
    take.update({"placement": shots["placement"], "n_shots": total, "n_camera_frames": shots["n_camera_frames"],
                 "sample": shots.get("sample")})

    if hasattr(adapter, "prepare_take"):   # optional: what an adapter must set before the world is held
        adapter.prepare_take(shots)
    check = PictureCheck()
    fps = float(shots.get("fps") or 30)
    cap_log = open(os.path.join(take_dir, "capture_log.jsonl"), "w", encoding="utf-8")
    steps_log = open(os.path.join(take_dir, "steps.jsonl"), "w", encoding="utf-8")
    # people, animals and vehicles near the rig at every clip frame (the obstacle check lists them
    # anyway): read by tools/npc_tracks.py for the QC loop's NPC categories
    tracks_log = open(os.path.join(take_dir, "npc_tracks.jsonl"), "w", encoding="utf-8")
    settle = settings["adapter"].get("settle")
    done = retries = 0
    t_shots = None
    use_obstacles = settings.get("obstacle_check") and "obstacles" in adapter.capabilities
    margin = float(settings.get("obstacle_margin") or 0.0)
    all_pos = np.array([s["pos"] for st in shots["steps"] for s in st["shots"]])
    centre = shots["placement"]["rig_center_world"]
    reach_m = obstacles.reach(all_pos, centre) + 6.0  # + the size of a wagon and its horses
    take["obstructions"] = []
    try:
        adapter.hide_subject(True)
        first = shots["steps"][0]["shots"][0]
        adapter.begin_frozen(first)
        take["render"] = adapter.render_settings()
        try:     # where the hidden player was left (parked, a ghost): people must not react to it
            take["subject_position"] = [round(float(v), 3) for v in adapter.subject_state()["position"]]
        except Exception:
            pass
        if use_obstacles:
            _clear_cameras(adapter, all_pos, centre, reach_m, margin, log, take,
                           max(margin, float(settings.get("obstacle_clear_margin") or 0.0)),
                           [s for st in shots["steps"] for s in st["shots"]],
                           float(settings.get("obstacle_front_m") if settings.get("obstacle_front_m") is not None
                                 else getattr(adapter, "obstacle_front_m", 0) or 0))
        # Optional (adapter attribute preroll_steps, 0 by default, so other games are unchanged):
        # time steps between holding the world and clip frame 1, for a game whose picture changes
        # once on its first steps (RDR2's shadows, docs/VISUAL_CHECKS.md D3)
        preroll = int(getattr(adapter, "preroll_steps", 0) or 0) if len(shots["steps"]) > 1 else 0
        # Optional (adapter attribute preroll_views, False by default): the pre-roll steps show the take's
        # cameras one after another, the last two the first pose again, so what a game streams in for a
        # view first rendered mid-take is there before clip frame 1 (Cyberpunk, QC round 2: a banner's
        # texture and a shadow arriving at clip frame 14 at Kabuki)
        views = []
        if preroll and getattr(adapter, "preroll_views", False):
            seen = set()
            for st_ in shots["steps"]:
                for sh in st_["shots"]:
                    cam = sh["name"].split("_", 1)[1].rsplit("_", 1)[0]
                    if cam not in seen or (st_["frame"] % 6 == 0 and "moving" in cam):
                        seen.add(cam)
                        views.append(sh)
            views = views[:max(0, preroll - 2)]
        # Optional (adapter attribute preroll_wait_s, 0 by default): once the views are done, the world held
        # at the first pose this many seconds of real time before the last pre-roll steps, so what loads
        # while the world is held (and shows at the next step) arrives before clip frame 1 (Cyberpunk, QC
        # round 3: a banner's texture and a grass patch changing once mid-clip, not at a fixed game time)
        wait_s = float(getattr(adapter, "preroll_wait_s", 0) or 0) if preroll else 0.0
        for i in range(preroll):
            if views:
                adapter.set_camera(views[i] if i < len(views) else first)
            if wait_s and i == min(len(views), preroll - 1):
                adapter.set_camera(first)
                time.sleep(wait_s)
                take["preroll_wait_s"] = wait_s
            adapter.advance(1.0 / fps)
        if views:
            adapter.set_camera(first)
        if preroll:
            take["preroll_steps"] = preroll
        t_shots = time.time()
        prev = None
        world_t = 0.0    # world time since clip frame 1, summed from the steps (some games' own timers stand still)
        for st in shots["steps"]:
            if prev is not None:
                for _ in range(st["frame"] - prev):
                    r = adapter.advance(1.0 / fps)
                    world_t += float(r.get("advanced_s") or 0.0)
                    steps_log.write(json.dumps(dict(r, to_frame=st["frame"], world_time_s=round(world_t, 6))) + "\n")
            prev = st["frame"]
            instant = adapter.instant()
            blocked = {}
            if use_obstacles:
                blocked, obs = _check_frame(adapter, st, centre, reach_m, margin)
                # the tracks reach further than the cameras' check (setting track_radius_m, 40 m): people in a
                # camera's view beyond the reach are tracked too (QC round 4, cyberpunk-025)
                track_m = float(settings.get("track_radius_m") or 0)
                if track_m > reach_m:
                    obs = adapter.obstacles(centre, track_m)
                tracks_log.write(json.dumps({"frame": st["frame"], "instant": instant, "reach_m": round(max(reach_m, track_m), 2), "things": [
                    {k: (np.round(np.asarray(v, float), 3).tolist() if k in ("center", "axes", "half") else v)
                     for k, v in o.items() if k in ("id", "kind", "owned", "center", "axes", "half")} for o in obs]}) + "\n")
                if blocked:
                    progress = done / total
                    what = sorted({b["kind"] for b in blocked.values()})
                    if progress < float(settings.get("retake_before", 2 / 3)):
                        raise Retake("clip frame %d: %d cameras inside or against a %s" % (
                            st["frame"], len(blocked), "/".join(what)), progress)
                    take["obstructions"].append({"frame": st["frame"], "shots": sorted(blocked),
                                                 "kinds": what, "progress": round(progress, 3)})
                    log("clip frame %d: %d cameras inside or against a %s; past %.0f%%, finishing the take" % (
                        st["frame"], len(blocked), "/".join(what), 100 * progress))
            for shot in st["shots"]:
                retries += _capture_shot(adapter, shot, st["frame"], raw_dir, take_dir, settle, check, instant,
                                         settings["shot_attempts"], cap_log, log, blocked.get(shot["id"]), world_t)
                done += 1
                if done % 250 == 0 or done == total:
                    el = time.time() - t_shots
                    log("%d/%d shots, %.2f s per shot, about %.0f min left" % (
                        done, total, el / done, (total - done) * el / done / 60))
            cap_log.flush()
            steps_log.flush()
            tracks_log.flush()
        take["render"] = adapter.render_settings()  # again, now that frames exist
        adapter.end_frozen()
        take["status"] = "captured"
    except Exception as e:
        take["status"] = "retake" if isinstance(e, Retake) else "failed"
        take["error"] = "%s: %s" % (type(e).__name__, e)
        try:
            adapter.end_frozen()
        except Exception:
            pass
        raise
    finally:
        cap_log.close()
        steps_log.close()
        tracks_log.close()
        try:
            adapter.hide_subject(False)
        except Exception:
            pass
        take.update({"shots_captured": done, "shots_recaptured": retries, "finished": now_iso(),
                     "seconds": round(time.time() - t_start, 1),
                     "seconds_per_shot": round((time.time() - t_shots) / done, 3) if done and t_shots else None})
        write_json(os.path.join(take_dir, "take.json"), take)
    log("take captured in %.1f min (%d shots recaptured)" % (take["seconds"] / 60, retries))
    return take


def _in_front(o, shots, front_m):
    """Indices of the shots a box stands within front_m of, inside the camera's view (the horizontal
    half angle of a 16:9 picture and 10 degrees more)."""
    pos = np.array([s["pos"] for s in shots], float)
    fwd = np.array([s["fwd"] for s in shots], float)
    vfov = np.radians(np.array([float(s.get("vfov_deg") or 60) for s in shots]))
    v = np.asarray(o["center"], float) - pos
    d = np.maximum(np.linalg.norm(v, axis=1), 1e-6)
    half = np.minimum(np.arctan(np.tan(vfov / 2) * 16 / 9) + np.radians(10), np.radians(85))
    near = d - max(float(h) for h in o["half"][:2]) <= front_m
    return np.nonzero(near & ((v * fwd).sum(axis=1) / d >= np.cos(half)))[0].tolist()


def _clear_cameras(adapter, positions, centre, reach_m, margin, log, take, clear_margin=None, shots=None, front_m=0.0):
    """At the start of a take: deletes everything holding any camera position of the take, or within
    clear_margin of one (default: margin). Something a game script owns is never deleted: inside a
    camera (margin) it makes the take a Retake; only near one, it stays. Records what it found in
    take["cleared"] (also when it raises Retake)."""
    obs = adapter.obstacles(centre, reach_m)
    clear_margin = margin if clear_margin is None else clear_margin
    hit = obstacles.hits(obs, positions, clear_margin)
    inside = obstacles.hits(obs, positions, margin) if clear_margin != margin else hit
    if front_m and shots:
        for k, o in enumerate(obs):
            if k not in hit:
                front = _in_front(o, shots, front_m)
                if front:
                    hit[k] = front
    ids = [obs[k]["id"] for k in hit]
    res = adapter.remove_obstacles(ids)
    record = {"near": len(obs), "in_cameras": [{"kind": obs[k]["kind"], "cameras": len(v), "box": obs[k]["approx"],
                                                 "inside": k in inside} for k, v in hit.items()],
              "clear_margin_m": clear_margin, "front_m": front_m, "removed": res["removed"], "skipped": res["skipped"],
              # what was deleted, for the QC loop's NPC categories (a person missing from the clips)
              "deleted": [{"kind": obs[k]["kind"], "center": [round(float(v), 2) for v in obs[k]["center"]]}
                          for k in hit if obs[k]["id"] not in set(res["skipped"])] if res["removed"] else []}
    log("start of take: %d people/animals/vehicles near the rig, %d hold cameras; %d entities deleted%s" % (
        len(obs), len(hit), res["removed"], ", %d not (owned by a game script)" % len(res["skipped"])
        if res["skipped"] else ""))
    take["cleared"] = record
    skipped_inside = [i for i in res["skipped"] if any(obs[k]["id"] == i for k in inside)]
    if skipped_inside:
        raise Retake("a camera is inside something a game script owns, which is never deleted", 0.0)
    if ids:
        adapter.wait_frames(10)  # let the deletion reach the rendered frame
    return record


def _check_frame(adapter, step, centre, reach_m, margin):
    """({shot id: {"kind": ...}} for this clip frame's cameras inside or against something, the
    obstacles listed)."""
    obs = adapter.obstacles(centre, reach_m)
    pos = [s["pos"] for s in step["shots"]]
    out = {}
    for k, idx in obstacles.hits(obs, pos, margin).items():
        for i in idx:
            out[step["shots"][i]["id"]] = {"kind": obs[k]["kind"]}
    return out, obs


def _capture_shot(adapter, shot, frame, raw_dir, take_dir, settle, check, instant, attempts, cap_log, log,
                  obstructed=None, world_t=None):
    """Captures one shot, retrying after a failed check. Returns the number of retries."""
    for attempt in range(attempts):
        dst = os.path.join(raw_dir, "%s.bmp" % shot["id"])
        adapter.set_camera(shot)
        info = adapter.capture(dst, settle)
        pic_problems, stats = check.check(dst, key=shot["name"].split("_", 1)[1].rsplit("_", 1)[0])
        problems = list(info.get("health", {}).get("problems", [])) + pic_problems
        if problems:
            kept = dst + ".rejected%d" % attempt
            shutil.move(dst, kept)
        else:
            kept = dst
        rec = {"id": shot["id"], "name": shot["name"], "frame": frame, "file": os.path.relpath(kept, take_dir),
               "attempt": attempt, "accepted": not problems, "problems": problems, "picture": stats}
        if world_t is not None:      # the world time since clip frame 1, from the steps (QC: 1/fps between clip frames)
            rec["world_time_s"] = round(world_t, 6)
        now = time.time()            # real time (UTC): what loads while the world is held shows against it
        rec["wall_time"] = time.strftime("%H:%M:%S", time.gmtime(now)) + ".%03d" % int((now % 1) * 1000)
        for k, v in info.items():  # the adapter's fields never replace the take's own ("frame" is the clip frame)
            if k != "health":
                rec["adapter_" + k if k in rec else k] = v
        if obstructed:
            rec["camera_inside"] = obstructed["kind"]  # captured anyway: the take was past retake_before
        cap_log.write(json.dumps(rec) + "\n")
        if not problems:
            return attempt
        log("shot %s (%s): %s" % (shot["id"], shot["name"], "; ".join(problems)))
        cap_log.flush()
        if not adapter.recover():
            raise TakeFailed("could not recover from: " + "; ".join(problems))
        if adapter.instant() != instant:
            raise TakeFailed("the frozen instant moved while recovering; the take cannot continue")
    raise TakeFailed("shot %s failed its checks %d times" % (shot["id"], attempts))
