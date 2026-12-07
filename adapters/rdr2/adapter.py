"""RDR2 story mode, through capture_loader.lua (RedLua), the ReShade add-on, and direct
writes to the engine's render camera while the photo-mode freeze holds the world.

World frame: metres, right-handed, +Z up. Heading (degrees) is counter-clockwise from +Y
(north): forward = (-sin h, cos h, 0).

Settings (job settings "adapter"):
    settle        ticks between a camera write and its capture (40; README: settle test)
    step_scale    time scale while stepping the frozen world (0.03; 0.1 until 2026-12-03, when a step under
                  Proton was 9-27 ticks of 1.3-1.9 ms and steps came out 30.3-36.6 ms though they averaged
                  1/30 s, QC rdr2-026: at 0.03 a tick is about a third of that, and each tick of a step
                  is still the same game time, since shrinking the last ones kicks cloth, AGENTS.md 7)
    first_settle  ticks on the first shot before exposure is locked (90)
    clock_ms_per_minute  how many milliseconds of world time make a game minute during a take
                  (60000: real time; the game's own is 2000, a clock 30 times real time, under which
                  each 1/30 s step moved the sky's light by a second: frames drifted 3-9% darker or
                  brighter over 30 clip frames at Saint Denis, 0.0% at real time; 2026-11-24,
                  tools/hold_step_check.py). 0 leaves the game's. Given back when the take ends
    clock_settle  ticks after setting the clock (240)
    weather       the weather set and held at a location after the teleport (HIGHPRESSURE, a cloudless sky;
                  "free" leaves the game's). SUNNY until 2026-12-03: its clouds crossed the sun between
                  time steps, so clips flickered and drifted by different amounts at every place and take
                  (+1.6%, -5%, -20% over 30 clip frames). At Saint Denis over 30 steps (tools/hold_step_check.py)
                  SUNNY gave roughness 2.89/5.23 with 6.7/12.2% of pixels off by more than 12; HIGHPRESSURE gave
                  0.28/0.43 and 0.01/0.12%, with a smooth -1.2/-1.3% left (QC rdr2-009)
    step_view     "first": every time step renders the take's first pose, the view the exposure was
                  locked on ("last" leaves whichever shot came last). The photo-mode exposure lock holds
                  only while the world is frozen: in a step the eye adapts towards the view on screen, so
                  the clips drifted -8% to +2.5% over their first 12-18 clip frames and then held, the
                  sign set by the views the steps happened to show (QC round 4, rdr2-009, 2026-12-03).
                  Nor does the lock hold in the held world after a step: the photo mode's defreeze drops
                  it, and the eye then adapts frame by frame to the views shot. So every step ends with
                  the lock taken again, once (not before every pose: a relock per pose leaked, 48.48 ->
                  38.63 over 200 views). Saint Denis plaza, 2026-12-05 (probes/step_exposure_probe.py,
                  the take's 732 clip-frame-1 views at 40 ticks): held at one view 150 s, 45.55 +- 0.03;
                  through the views with no step since the lock, 48.49 -> 48.48 over 200 views; after 5
                  steps 48.13 -> 41.24 over 100 views, -23% over 732 (per frame: 10 ticks a view -1.2,
                  120 ticks -8.8 per 50 views); after 5 steps and the lock again 47.50 -> 47.52 (unlock
                  and lock, a refreeze or RESET_ADAPTATION first held as well). RealityFX off changed
                  nothing (47.07 -> 34.48 against 48.15 -> 34.47 over 400 views). This was capture QC's
                  frame-1 flash and the 8-20% exposure drift over the fixed cameras of the plaza,
                  theater and Valentine takes of 2026-12-04. With the relock (the same probe through
                  the adapter): after 45 pre-roll steps 48.22 -> 48.22 over 200 views, 48.24 after 327
                  more, then 48.23-48.28 over 5 steps. The first take with it (Valentine farm track,
                  2026-12-05): the 126 fixed cameras drift at most 0.47 levels over 120 clip frames
                  (11-29 before), the first step at most 0.11, the largest 0.26 (6-11 before)
    park_height   metres to park the hidden player above the location during a take (10; 0 =
                  stay at the spot). Measured 2026-11-20: 200 m costs no render detail; in Rhodes
                  10, 30 and 200 m did not change the number of people near the spot
    crowd_walkers, crowd_riders, crowd_wagons  how many people on foot, riders and wagons of the place's own
                  kinds the session adds right before a take holds the world (prepare_take; session command
                  crowd, 10/3/1). Nathan, 2026-12-07: the first 15 captures were sparse in moving things. The
                  models are those of the ambient people within 150 m who walk, ride or drive a wagon there,
                  none where the place has none (no riders on the Bayou Nwa street). Walkers start on the
                  walkable mesh 8-20 m out (crowd_radius 20) and walk across the place to the far side; riders
                  and wagons on the nearest road nodes, riding and driving on; all the session's own, as
                  keep's, the player invisible and ignored first. crowd_settle_s (6): seconds the world runs
                  before the take goes on. Measured 2026-12-07 (probes/crowd_probe.py, people within 15/30 m
                  right after the teleport, then 12 and 27 s after crowd): Valentine main street 2/4 -> 19/29
                  -> 17/37, Saint Denis saloon street 0/4 -> 15/43 -> 11/37; with the crowd off 20 and 40 s
                  after the teleport 7/12 and 8/14, 1/25 and 4/26. Wandering instead of crossing, the gain had
                  fallen to +6 and +3 within 30 m 40 s after (they had left). A 30-clip-frame take replayed at
                  Saint Denis Bayou Nwa (tools/replay_take.py, 89 shots): people within 10/20/40 m of the rig
                  centre 0/3/16 -> 5/14/25, no retake. Walkers pass through the rig, so a camera can end up
                  inside one (a retake before two thirds of the take): the retake rate is to watch (BACKLOG).
                  The sheets show them walking in both directions, riders on the street, a mule cart driving
    population    what holds the game's population while a take steps. keep (the default): the
                  density multipliers at 0 on every frame the world runs, everyone within keep_radius
                  (150 m) of the first camera the session's own (mission entities, given back at the
                  end; obstacles and remove still treat them as deletable), and those walking on foot
                  sent off again (TASK_WANDER_STANDARD: made the session's own, walkers stop, the
                  people moving 40% -> 28%); density: the multipliers alone; off: neither. Measured
                  2026-12-05 (probes/keep_probe.py, 120 steps of 1/30 s after 45 pre-roll): with
                  nothing, people went and came 40-80 m out (Saint Denis street wagons 6 gone and 11
                  new within 57 m; plaza corner 3 gone and Valentine main street 2 gone within 77 m;
                  in a take: a woman about 40 m out gone at clip frame 65 in four cameras); density
                  alone 0, 0 and 1 (gone at 61 m); keep 0 at all three, the people moving 34% -> 34%,
                  32% -> 36%, 31% -> 29%, animals and vehicles as before. The take records it
                  (population: held, kept). Checked live: kept people listed as not owned (0 of 30)
                  and deleted with their group (a rider: 3). Once in eight releases the game stopped
                  answering right after (the next teleport, 2026-12-05 08:21); the worker restarts a
                  game that goes quiet. The release gives everyone back at once, and what keep
                  reports owned (left alone) is the game's own scripts' (probes/release_probe.py,
                  factory lane, 2026-12-05: a freshly started game's first keep, nothing kept before,
                  owned 29 of 95 within 150 m, 5 of 66 a minute earlier right after the teleport;
                  mission entities 99 held -> 30 at once on the release of 66; those 30 gone or
                  given back by the game within 41 s; a keep after that owned 4). The pool's takes
                  saw owned 5, 9 and 33 (a retake 41 s after a release); a script's entity in a
                  camera is a retake, never a delete
    lock_white_point  with DLSS 5 installed (OptiScaler.asi in the game folder), hold its white point
                  for the take at what its meter settled on for the first shot, after the exposure
                  lock (True). Left on automatic it meters every view: in Saint Denis, 2026-11-22,
                  the logged paper white went 1-232x over one frozen run, and a view shot 40 ticks
                  after the sky came out 1.4 levels brighter (mean change 5.2, p99 40) than settled
                  (tools/exposure_check.py), though the game's exposure was locked
"""
import math
import os
import shutil
import subprocess
import time

import numpy as np

from capture import config
from capture import obstacles as obstacles_geom
from capture.adapter import Adapter, AdapterError

from ..common.optiscaler_live import OptiScalerLive
from . import render_camera as rc
from . import launch, window, zones
from .mem import Process, find_pid
from .session import CAPTURES, CamSession, heartbeat_age, vec

HERE = os.path.dirname(os.path.abspath(__file__))
def game_dir():
    """The game folder: RDR2_DIR, then this machine's config (written by `capture install`), then the default place."""
    from .install import DEFAULT_GAME_DIR
    return os.environ.get("RDR2_DIR") or config.game("rdr2").get("game_dir") or DEFAULT_GAME_DIR

# camrig/v1 (x, y up, z) -> game (x, -z, y): rig +Y (up) to game +Z, rig +Z to game -Y.
A = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]])

DEFAULTS = {"settle": 40, "step_scale": 0.03, "first_settle": 90, "clock_ms_per_minute": 60000, "clock_settle": 240, "park_height": 10.0,
            "lock_white_point": True, "weather": "HIGHPRESSURE", "step_view": "first", "population": "keep",
            "keep_radius": 150.0, "crowd_walkers": 10, "crowd_riders": 3, "crowd_wagons": 1, "crowd_radius": 20.0,
            "crowd_settle_s": 6.0}


def _rz(deg):
    h = math.radians(deg)
    return np.array([[math.cos(h), -math.sin(h), 0.0], [math.sin(h), math.cos(h), 0.0], [0.0, 0.0, 1.0]])


def _write_text(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    for _ in range(100):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.02)
    os.replace(tmp, path)


def _reshade_preset():
    try:
        with open(os.path.join(game_dir(), "ReShade.ini"), encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.strip().startswith("PresetPath="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return None


class RDR2Adapter(Adapter):
    name = "rdr2"
    capabilities = frozenset({"obstacles", "raycast"})
    # Shadows change once on a take's first steps (Saint Denis, 2026-11-24: a house's gable sunlit
    # in clip frames 1-2, in shade from 3 on, in two of four takes): the take loop steps this many
    # times before clip frame 1 (capture/runner.py). 3 until QC round 2 (2026-12-02), when the fixed
    # cameras still brightened 1.2-2.7% over the first 10 clip frames and then held (rdr2-009); 15
    # until round 4 (2026-12-03), when they still moved 1-3% over the first 12-18 clip frames. Held,
    # the picture does not move (one pose every 200 frames over 3,000: 80.80 throughout, Saint Denis);
    # it is the steps that move it, mostly through Reality Redemption 2, about 30 of them before it
    # holds. So 45 (about 45 s more per take at step_scale 0.03)
    preroll_steps = 45

    def __init__(self, settings=None):
        super().__init__(dict(DEFAULTS, **(settings or {})))
        self.sess = None
        self.proc = None
        self.frame = None
        self.clock_rate0 = None    # the game's clock rate (ms per game minute) before a take changed it
        self.hwnd = None
        self.subject_hidden = False
        self.frozen = False
        self.exposure_locked = False   # the take's photo-mode exposure lock, taken again after every step
        self._step_debt = 0.0      # world time the earlier steps of a take missed by (advance)
        self.last_size = None
        self._parked_from = None
        self.dlss5 = OptiScalerLive(game_dir())   # DLSS 5, if installed there
        self.white_point = None    # DLSS 5's white point held for the take, if any
        self.kept = None           # what `keep` answered when the world was first held
        self.population_held = None   # the population setting in force for the take (density, keep)
        self.crowd = None             # what `crowd` placed before the take held the world (crowd_walkers)
        self.crowd_at = None          # where go_to went last: the crowd's centre

    # --- lifecycle -------------------------------------------------------------------------
    def _running(self):
        try:
            find_pid()
            return heartbeat_age() < 5
        except RuntimeError:
            return False

    def ensure_ready(self, restart=True):
        if self._running():
            return
        if not restart:
            raise AdapterError("RDR2 is not running with capture_loader.lua (no heartbeat)")
        try:
            launch.start(game_dir())
        except (RuntimeError, subprocess.SubprocessError) as e:
            raise AdapterError("game restart failed: %s" % e)
        if not self._running():
            raise AdapterError("game restart failed: no loader heartbeat")

    def open(self):
        self.hwnd = window.find_game_window(find_pid())
        # The game must be the foreground window: it may pause without focus. Right after a
        # start, RedLua's console window holds the front and the game does not take focus for
        # a while (over 20 s seen on 2026-11-20), so keep trying for up to two minutes.
        for _ in range(120):
            if not self.hwnd or window.focus(self.hwnd):
                break
            time.sleep(1.0)
        else:
            raise AdapterError("could not bring the game window to the front")
        if self.sess is None:
            # 72 h as GTA V's (12 h from the open, retakes included, ended GTA V takes, 2026-12-07); idle_s ends
            # a session whose Python side is gone
            self.sess = CamSession(idle_s=900, timeout_s=72 * 3600)

    def close(self):
        if self.sess is not None:
            try:
                if self.frozen:
                    self.end_frozen()
            except Exception:
                pass
            self.sess.end()
            self.sess = None
        if self.proc is not None:
            self.proc.close()
            self.proc = None
        self.frame = None

    def render_settings(self):
        out = {"window_client_size": window.client_size(self.hwnd), "frame_size": self.last_size,
               "reshade_preset": _reshade_preset(), "settle_ticks": self.settings["settle"],
               "park_height_m": float(self.settings.get("park_height") or 0)}
        if self.white_point is not None:
            out["dlss5"] = {"white_point_held": self.white_point, "by": "OptiScaler DLSS 5 fork, WhitePointSource=0"}
        if self.clock_rate0:
            out["clock_ms_per_game_minute"] = int(self.settings["clock_ms_per_minute"])
        if getattr(self, "weather", None):
            out["weather"] = self.weather
        if getattr(self, "crowd", None):
            out["crowd"] = self.crowd
        if self.population_held:
            out["population"] = {"held": self.population_held}
            if self.kept:
                out["population"]["kept"] = {k: int(self.kept.get(k) or 0) for k in (
                    "kept_people", "kept_animals", "kept_vehicles", "owned", "walking", "wandering")}
                out["population"]["keep_radius_m"] = float(self.settings["keep_radius"])
        return out

    # --- conventions -----------------------------------------------------------------------
    def rig_rotation(self, facing_deg):
        # Rig subject faces +Z, which A sends to game -Y; turn by facing + 180 so it faces
        # the game heading facing_deg.
        return _rz(facing_deg + 180.0) @ A

    def heading_basis(self, heading_deg):
        h = math.radians(heading_deg)
        return (-math.sin(h), math.cos(h), 0.0), (math.cos(h), math.sin(h), 0.0), (0.0, 0.0, 1.0)

    # --- the world ---------------------------------------------------------------------------
    @staticmethod
    def _title(st, key="zones"):
        z = [int(float(v)) for v in st.get(key, "").split()] if st.get(key) else []
        if len(z) < 6:
            return None
        return zones.title({12: z[0], 11: z[1], 1: z[2], "water": z[3], 10: z[4], 0: z[5]})

    def place_title(self, position):
        """Readable place name at a world point (no need to be there)."""
        st = self.sess.cmd("place", "%.4f %.4f %.4f" % tuple(position[:3]))
        return self._title(st, "place_zones")

    def subject_state(self):
        st = self.sess.cmd("state")
        p = vec(st["player"])
        g = self.ground_point(p)
        return {"position": list(g), "facing_deg": float(st.get("player_heading", 0.0)), "clock": st.get("clock"),
                "title": self._title(st)}

    def go_to(self, position, facing_deg):
        # The player's position stays frozen afterwards (no stumble), until the session ends.
        r = self.sess.cmd("teleport", "%.4f %.4f %.4f %.4f 900 1" % (position[0], position[1], position[2], facing_deg),
                          timeout=180)
        if r.get("loaded") != "true":
            # Once more, with twice the time: right after the game started (Saint Denis) and on a
            # third take in a row (Rhodes) the scene was not in within 900 ticks (2026-12-03), and a
            # take failed for it; streaming goes on meanwhile, so a second wait mostly finds it in
            self.sess.cmd("wait", 300)
            r = self.sess.cmd("teleport", "%.4f %.4f %.4f %.4f 1800 1" % (position[0], position[1], position[2], facing_deg),
                              timeout=300)
        if r.get("loaded") != "true":
            raise AdapterError("the scene did not load around %s (%s ticks)" % (position, r.get("ticks")))
        self.sess.cmd("wait", 120)  # level of detail catches up
        # The weather held at every location (setting weather; "free" leaves the game's own): left free,
        # Lakeshore's QC round 2 clip was overcast at noon and darkened 7-9% over its 30 clip frames
        # (2026-11-30), and the corner probe's runs split by weather (BACKLOG)
        if self.settings.get("weather") and self.settings["weather"] != "free":
            self.weather = self.set_weather(self.settings["weather"])
        self.crowd, self.crowd_at = None, list(position)

    def prepare_take(self, shots):
        """Right before the take holds the world: more of what moves at the place (crowd_walkers), sent here
        and not in go_to so that they are still near when it is held, and scouting previews stay as they are."""
        self.crowd = None
        counts = [int(self.settings.get(k) or 0) for k in ("crowd_walkers", "crowd_riders", "crowd_wagons")]
        if not any(counts) or not getattr(self, "crowd_at", None):
            return
        p = self.crowd_at
        # nobody new may notice the player standing there: invisible and ignored now, parked by hide_subject next
        self.sess.cmd("player_visible", 0)
        self.sess.cmd("ghost", 1)
        r = self.sess.cmd("crowd", "%.3f %.3f %.3f %.1f %d %d %d" % (
            p[0], p[1], p[2], float(self.settings.get("crowd_radius") or 20), *counts), timeout=120)
        self.crowd = {"asked": counts, "placed": [int(r.get(k) or 0) for k in ("crowd_walkers", "crowd_riders", "crowd_wagons")],
                      "kinds_found": [int(v) for v in (r.get("kinds") or "0 0 0").split()],
                      "off_mesh": int(r.get("off_mesh") or 0), "crossing": int(r.get("crossing") or 0),
                      "radius_m": float(self.settings.get("crowd_radius") or 20),
                      "settle_s": float(self.settings.get("crowd_settle_s") or 0)}
        time.sleep(float(self.settings.get("crowd_settle_s") or 0))

    def publish_locations(self, locations):
        """Writes the saved locations and the zone name table where the in-game scout overlay
        (lua/scout_overlay.lua) reads them."""
        d = os.path.join(CAPTURES, "scout")
        os.makedirs(d, exist_ok=True)
        lines = []
        for loc in locations:
            if loc.get("game") != self.name:
                continue
            x, y, z = loc["position"]
            title = (loc.get("title") or "").replace("|", "/").replace(" · ", " / ")  # the game font is ASCII
            lines.append("%s|%s|%.3f|%.3f|%.3f|%.2f" % (loc["id"], title, x, y, z, loc.get("facing_deg", 0.0)))
        _write_text(os.path.join(d, "locations.txt"), "\n".join(lines) + "\n")
        _write_text(os.path.join(d, "zone_names.txt"),
                    "\n".join("%d|%s" % (h, n) for h, n in sorted(zones.name_table().items())) + "\n")

    def ground_point(self, position):
        g = self.sess.cmd("ground", "%.4f %.4f %.4f" % (position[0], position[1], position[2] + 2.0))
        z = float(g["ground_z"]) if g["ground_found"] == "true" else position[2]
        return [float(position[0]), float(position[1]), z]

    def set_clock(self, hhmm):
        hh, mm = (int(v) for v in hhmm.split(":"))
        clock = self.sess.cmd("clock", hh, mm)["clock"]
        n = int(self.settings["clock_settle"])
        self.sess.cmd("wait", n, timeout=60 + n / 10.0)
        return clock

    def set_weather(self, name):
        """Changes to a weather type at once and holds it (SUNNY, CLOUDS, OVERCAST, RAIN, THUNDERSTORM,
        FOG, ...); "free" lets it change again. Checked: the game reads back the type asked for."""
        if name.lower() == "free":
            return self.sess.cmd("weather", "free")["weather"]
        r = self.sess.cmd("weather", name)
        self.sess.cmd("wait", 30)       # holding in the same frame keeps the old weather
        st = self.sess.cmd("weather", "hold")
        same = lambda a, b: int(float(a)) % (1 << 32) == int(float(b)) % (1 << 32)  # noqa: E731
        # hashes from 2^31 up come back signed from one side (HIGHPRESSURE: 4121459557, 2026-12-03)
        if not same(st["weather_next"], r["weather_hash"]):
            raise AdapterError("the weather did not change to %s (the game has %s)" % (name, st["weather_next"]))
        return r["weather"]

    def hide_subject(self, hidden):
        """Takes the player out of the scene: invisible, plus the "ghost" natives (everyone
        ignores the player, law off, silent, invincible, no collision), so NPCs and traffic
        do not react to or get stuck on an invisible player (out/probes/npc, 2026-11-20).
        With the setting park_height > 0 the player is also parked that high above, with
        streaming focus kept at the location."""
        self.sess.cmd("player_visible", 0 if hidden else 1)
        self.sess.cmd("ghost", 1 if hidden else 0)
        h = float(self.settings.get("park_height") or 0)
        if hidden and h > 0:
            x, y, z = vec(self.sess.cmd("state")["player"])
            gz = self.ground_point((x, y, z))[2]
            self._parked_from = (x, y, gz + 1.0)   # as the player's position reads when standing there
            # a ped set to z reads back at z + 1, so this reads ground + 1 + h: h above standing
            self.sess.cmd("park", "%.3f %.3f %.3f" % (x, y, gz + h))
            self.sess.cmd("focus", "%.3f %.3f %.3f" % (x, y, gz))
        elif not hidden and getattr(self, "_parked_from", None):
            x, y, z = self._parked_from
            self.sess.cmd("focus", "clear")
            self.sess.cmd("teleport", "%.3f %.3f %.3f 0 900 1" % (x, y, z - 1.0), timeout=180)
            self._parked_from = None
        self.subject_hidden = hidden

    def view(self, pos, fwd, up, vfov_deg, path):
        pitch, yaw = rc.pitch_yaw(fwd)
        self.sess.pose(pos, pitch, yaw, vfov_deg)
        self.sess.cmd("wait", 45)
        r = self.sess.cmd("capture", "view")
        shutil.move(self.sess.local(r["file"]), path)

    # --- frozen capture ----------------------------------------------------------------------
    def begin_frozen(self, first_shot):
        self._step_debt = 0.0
        if self.proc is not None:
            self.proc.close()
        self.proc = Process(write=True)
        player = vec(self.sess.cmd("state")["player"])
        found, _ = rc.calibrate(self.sess, self.proc, player)
        pitch, yaw = rc.pitch_yaw(first_shot["fwd"])
        rate = int(self.settings.get("clock_ms_per_minute") or 0)
        if rate:
            # the clock at real time for the take, so a step moves the sky as much as the world
            self.clock_rate0 = int(self.sess.cmd("clockrate")["clock_ms_per_minute"])
            self.sess.cmd("clockrate", rate)
        self.sess.pose(first_shot["pos"], pitch, yaw, first_shot["vfov_deg"])
        self.sess.cmd("wait", 60)
        self.sess.cmd("freeze")
        self.frozen = True
        self.sess.cmd("wait", 20)
        chosen = rc.pick_render_frame(self.sess, self.proc, found)
        if len(chosen) != 1:
            raise AdapterError("render camera frame not found (%d candidates)" % len(chosen))
        self.frame = chosen[0]
        self.set_camera(first_shot)
        self._step_shot = first_shot
        self.sess.cmd("wait", self.settings["first_settle"])
        self.sess.cmd("exposure", "lock")
        self.exposure_locked = True
        mode = self.settings.get("population") or "off"
        self.kept, self.population_held = None, None
        if mode in ("density", "keep"):
            # the game's population neither adds nor takes away anyone while the take steps: its
            # density multipliers at 0 every frame the world runs (see the module notes, population)
            self.sess.cmd("density", 0)
            self.population_held = mode
        if mode == "keep" and float(self.settings.get("keep_radius") or 0) > 0:
            # ...and everyone around the rig the session's own, the walkers sent off again
            p = first_shot["pos"]
            self.kept = self.sess.cmd("keep", "%.3f %.3f %.3f %.1f 1" % (p[0], p[1], p[2], float(self.settings["keep_radius"])))
        if self.settings.get("lock_white_point") and os.path.exists(os.path.join(self.dlss5.folder, "OptiScaler.asi")):
            # DLSS 5's automatic white point follows each view like an auto-exposure: hold what it
            # settled on for this first shot (adapters/common/optiscaler_live.py)
            self.white_point = self.dlss5.lock_white_point()

    def set_camera(self, shot):
        rc.write_pose(self.proc, self.frame, shot["pos"], shot["right"], shot["fwd"], shot["up"], shot["vfov_deg"])

    def capture(self, path, settle):
        r = self.sess.cmd("shoot", int(settle or self.settings["settle"]), "shot", timeout=60)
        shutil.move(self.sess.local(r["file"]), path)
        self.last_size = [int(r["width"]), int(r["height"])]
        return {"width": int(r["width"]), "height": int(r["height"]), "rendered_pos": r["rendered_pos"],
                "rendered_fov": r["rendered_fov"], "game_timer": int(r["game_timer"]), "player_pos": r["player"],
                "health": {"problems": self._problems(r)}}

    def advance(self, seconds):
        """`seconds` of world time: the world released at step_scale until its summed frame times
        reach the nearest tick to `seconds` plus what the earlier steps missed by, so a take's
        clip frames stay on 1/fps however the ticks fall (each step within half a tick)."""
        target = float(seconds) + self._step_debt
        if self.settings.get("step_view") == "first" and getattr(self, "_step_shot", None):
            self.set_camera(self._step_shot)    # the eye adapts during a step: always to the locked view
        r = self.sess.cmd("advance", "%.9f %.4f" % (max(target, 0.0), self.settings["step_scale"]), timeout=120)
        if self.exposure_locked:
            self.sess.cmd("exposure", "lock")   # the defreeze dropped it (step_view, 2026-12-05)
        advanced = float(r["advanced_s"])
        self._step_debt = target - advanced
        return {"advanced_s": advanced, "asked_s": float(seconds), "carried_in_s": round(target - float(seconds), 9),
                "late_tick_s": float(r.get("late_tick_s") or 0.0), "ticks": int(r["ticks"]), "timer_ms": int(r["timer_ms"])}

    def instant(self):
        return int(self.sess.cmd("state")["game_timer"])

    def screen_grab(self):
        return window.grab(self.hwnd) if self.hwnd else None

    # keys no keyboard has, for mods switched by key: virtual-key code, scan code
    KEYS = {"F13": (0x7C, 0x64), "F14": (0x7D, 0x65), "F15": (0x7E, 0x66), "F16": (0x7F, 0x67)}

    def press_key(self, key):
        vk, scan = self.KEYS[key]
        if not window.press_vk(self.hwnd, vk, scan):
            raise AdapterError("the game window is not in front; %s not sent" % key)

    def wait_frames(self, n):
        self.sess.cmd("wait", int(n))

    def _problems(self, st):
        problems = []
        if self.hwnd and not window.is_foreground(self.hwnd):
            problems.append("game window lost focus")
        if st.get("pause_menu") == "1":
            problems.append("pause menu active")
        if self.subject_hidden and st.get("player_visible") == "1":
            problems.append("player visible")
        if self.frozen and st.get("frozen") != "1":
            problems.append("world not frozen")
        return problems

    def health(self):
        return {"problems": self._problems(self.sess.cmd("state"))}

    def recover(self):
        """Refocus the window, wait for the pause menu to close, hide the player again,
        and let the picture settle. The world stays frozen throughout."""
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.hwnd and not window.is_foreground(self.hwnd):
                window.focus(self.hwnd)
            st = self.sess.cmd("state")
            if self.subject_hidden and st.get("player_visible") == "1":
                self.sess.cmd("player_visible", 0)
            if not self._problems(self.sess.cmd("wait", 10)):
                self.sess.cmd("wait", self.settings["settle"])
                return True
            time.sleep(0.5)
        return False

    # --- the scene ------------------------------------------------------------------------------
    def raycast(self, starts, ends):
        """Line probes against terrain, buildings, objects, glass and foliage (not people, animals
        or vehicles). Returns (hit bool N, points N x 3, normals N x 3); about 7,500 rays/s."""
        starts, ends = np.asarray(starts, float), np.asarray(ends, float)
        inp, outp = os.path.join(CAPTURES, "rays_in.txt"), os.path.join(CAPTURES, "rays_out.txt")
        with open(inp, "w", encoding="utf-8") as f:
            for s, e in zip(starts, ends):
                f.write("%.3f %.3f %.3f %.3f %.3f %.3f\n" % (s[0], s[1], s[2], e[0], e[1], e[2]))
        self.sess.cmd("raycast", timeout=60 + len(starts) / 2000.0)
        hit = np.zeros(len(starts), bool)
        pts, nrm = np.zeros((len(starts), 3)), np.zeros((len(starts), 3))
        with open(outp, encoding="utf-8") as f:
            for i, line in enumerate(f):
                v = line.split()
                if v and v[0] == "1":
                    hit[i] = True
                    pts[i] = [float(x) for x in v[1:4]]
                    nrm[i] = [float(x) for x in v[4:7]]
        return hit, pts, nrm

    # --- moving things near the rig ------------------------------------------------------------
    def obstacles(self, center, radius):
        """People, animals and vehicles within radius, as oriented boxes (capture/obstacles.py)."""
        st = self.sess.cmd("obstacles", "%.3f %.3f %.3f %.3f" % (center[0], center[1], center[2], radius), timeout=60)
        out = []
        for n in range(1, int(st.get("obstacle_count", 0)) + 1):
            kind, owned, mn, mx, fwd = st["o%d" % n].split("|")
            box = obstacles_geom.obb_from_aabb([float(v) for v in mn.split()], [float(v) for v in mx.split()],
                                               [float(v) for v in fwd.split()])
            out.append(dict(box, id=n, kind=kind, owned=owned == "1"))
        return out

    def remove_obstacles(self, ids):
        """Deletes the listed obstacles (from the last obstacles() call) with their riders, mounts,
        occupants and draft horses; never anything a game script owns. {"removed": n, "skipped": [ids]}"""
        if not ids:
            return {"removed": 0, "skipped": []}
        r = self.sess.cmd("remove", " ".join(str(i) for i in ids))
        return {"removed": int(r.get("removed", 0)), "skipped": [int(v) for v in r.get("skipped", "").split(",") if v]}

    def end_frozen(self):
        try:
            self.exposure_locked = False
            self.sess.cmd("exposure", "unlock")
            if self.clock_rate0:
                self.sess.cmd("clockrate", self.clock_rate0)
                self.clock_rate0 = None
        finally:
            if self.population_held:
                try:
                    if self.population_held == "keep":
                        self.sess.cmd("keep", "release")
                    self.sess.cmd("density", 1)
                except Exception:   # noqa: BLE001 -- the session's end gives them back as well
                    pass
            self.sess.cmd("unfreeze")
            self.frozen = False
            if self.white_point is not None:
                self.white_point = None
                self.dlss5.unlock_white_point()
