"""GTA V Legacy story mode, through the shared RedLua loader (adapters/common), the ReShade
capture add-on, and a script camera held while the world is frozen.

Freeze: GTA V has no photo-mode freeze. SET_GAME_PAUSED stops rendering (a moved camera gives
the same frame), and SET_TIME_SCALE(0) still runs the world at a minimum step of 1/3000 s per
frame. With that minimum lowered to 1e-7 s (timestep.py) time scale 0 holds the world exactly:
over 480 frames nobody moved and the same pose gave identical frames, while a moved script
camera still renders (2026-11-21, probes/freeze_probe.py). A step of exactly 0 crashes the game.

Unlike RDR2's photo-mode freeze, GTA V's own script camera renders while frozen, so each pose
is set with camera natives (no memory writes), roll included.

World frame: metres, right-handed, +Z up. Heading (degrees) is counter-clockwise from +Y
(north): forward = (-sin h, cos h, 0); the same RAGE conventions as RDR2.

Settings (job settings "adapter"):
    settle        frames between a camera move and its capture (80: with 40 the ray-traced reflections on
                  Vinewood's marble still sparkled between neighbouring sweep poses, brightness jitter
                  along the sweep 0.43 against 0.054 with 80; QC round 1, gtave-008)
    step_frame_s  world time per frame while stepping the frozen world (0.0005 s: 67 frames per 1/30 s)
    first_settle  frames on the first shot (90)
    clock_settle  frames after setting the clock (240)
    park_height   metres to park the hidden player above the location during a take (10; 0 = stay)
    min_step      the engine's minimum time step while frozen, seconds (1e-7; the game's own is 1/3000)
    populate_s    seconds the world runs after a teleport, so people and traffic stream in (45)
    crowd         walkers of our own spawned around a location after the teleport (12; 0 = none)
    crowd_radius  metres they walk about in around the location (10; 12 until QC round 3: Legion's 10
                  walkers were all outside the clip's 8.7 m reach)
    keep_radius   the people and vehicles within this many metres of the first camera become the
                  session's own when the world is first held, so the game cannot remove them while
                  the world steps (150; 0 = not). Given back when the session ends
    stream_wait_frames  at most this many frames the first pose is held after first_settle while the game's
                  streaming system still has requests (GET_NUMBER_OF_STREAMING_REQUESTS; 600, 0 = not): the pool's
                  Pillbox Hill street take, 2026-12-07, had the road's detail texture missing from its first shots,
                  arriving a few shots into clip frame 1 (cameras 11-12 +3-10%). Every shot logs `streaming`.
                  On instance 50 there the count was 0 from the start and at all 126 shots (a warm game); whether
                  a texture's detail counts as a request is not known yet (docs/VISUAL_CHECKS.md E6)
    keep_mode     probes only (0): 1 lists who keep would take but marks nobody, 2 marks them but sets no
                  walker off again
    keep_max      probes only (0 = no cap): keep marks at most this many
    lock_white_point  with DLSS 5 installed (OptiScaler.asi in the game folder), hold its white point
                  for the take at what its meter settled on for the first shot (True). Left on
                  automatic it meters every view like an auto-exposure: at Vinewood, 2026-11-22, the
                  logged paper white went 0.29-1.41x over one frozen run and one view shot six times
                  came out at 102.3-104.7 mean luma (tools/exposure_check.py)
    eye_lock      hold the game's eye adaptation from the hold to its end (True): the three adaptation
                  step settings written 0 in the visual settings and their two live copies (eyelock.py).
                  Without it a take's fixed cameras crept brighter through each held clip frame and
                  darker at each step: 0.94 (Vespucci) to 0.81 (Vinewood) of clip frame 1 between
                  sweeps, back to 1.0 after each (pool takes, 2026-12-05); with it a take-like run
                  held 0.9999-1.0000 over five clip frames (probes/adaptation_probe.py, 2026-12-06).
                  If the places are not found the take goes on and its render settings say so

While frozen the population multipliers are 0: with more people than its budget the game
despawns and spawns people even in a frozen world (7 gone and 9 new within 60 m over 3,000
frozen frames); with the multipliers at 0 nothing moved, appeared or went (2026-11-21). They do
not stop it removing people while the world steps between clip frames: over 30 steps of 1/30 s
at Vinewood (2026-11-23, tools/hold_step_check.py, 150 m) 5 people and 2 cars went, 50-130 m out,
which 30-clip-frame takes showed as people vanishing in the background. So the people and cars
around the rig are made the session's own for the take (keep_radius, session command keep).
"""
import math
import os
import shutil
import time

import numpy as np

from capture import config
from capture.adapter import Adapter, AdapterError

from ..common import mem, redlua, window
from ..common.optiscaler_live import OptiScalerLive
from . import install, install_enhanced, launch, settings_menu, zones
from .eyelock import EyeLock
from .timestep import MinStep

HERE = os.path.dirname(os.path.abspath(__file__))
EXE = launch.EXE
WINDOW_CLASS = launch.WINDOW_CLASS
EXCHANGE = install.EXCHANGE
EXCHANGE_ENHANCED = install_enhanced.EXCHANGE
SESSION_JOB = os.path.join(HERE, "lua", "jobs", "cam_session.lua")
CLIENT = (2560, 1440)

# camrig/v1 (x, y up, z) -> game (x, -z, y): rig +Y (up) to game +Z, rig +Z to game -Y.
A = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]])

DEFAULTS = {"settle": 80, "step_frame_s": 0.0005, "first_settle": 90, "clock_settle": 240, "park_height": 10.0,
            "min_step": 1e-7, "populate_s": 45, "crowd": 12, "crowd_radius": 10.0, "lock_white_point": True,
            "keep_radius": 150.0, "eye_lock": True, "stream_wait_frames": 600}


def game_dir(game="gtav"):
    """The game folder: this machine's config (written by `capture install`), GTAV_DIR for Legacy, then the default place."""
    folder = install_enhanced.FOLDER if game == "gtave" else install.FOLDER
    return (config.game(game).get("game_dir") or (os.environ.get("GTAV_DIR") if game == "gtav" else None)
            or install.default_game_dir(game, folder))


def _rz(deg):
    h = math.radians(deg)
    return np.array([[math.cos(h), -math.sin(h), 0.0], [math.sin(h), math.cos(h), 0.0], [0.0, 0.0, 1.0]])


def euler_from_axes(right, fwd, up):
    """(pitch, roll, yaw) in degrees, RAGE rotation order 2 (R = Rz(yaw) Rx(pitch) Ry(roll), camera
    right = +X, forward = +Y, up = +Z), for a camera with these world axes."""
    f = np.asarray(fwd, float) / np.linalg.norm(fwd)
    r = np.asarray(right, float) / np.linalg.norm(right)
    p = math.asin(max(-1.0, min(1.0, f[2])))
    y = math.atan2(-f[0], f[1])
    r0 = np.array([math.cos(y), math.sin(y), 0.0])
    u0 = np.array([math.sin(y) * math.sin(p), -math.cos(y) * math.sin(p), math.cos(p)])
    roll = math.atan2(-float(r @ u0), float(r @ r0))
    return math.degrees(p), math.degrees(roll), math.degrees(y)


class GTAVAdapter(Adapter):
    name = "gtav"
    capabilities = frozenset({"obstacles", "raycast"})
    # The frame darkens about 1% from clip frame 1 to 2 and then holds (QC round 1, gtave-005/006: Alamo
    # Sea, Vinewood; first step 2.0-2.7x the later ones): the take loop steps this many times before
    # clip frame 1 (capture/runner.py). 3 until QC round 4 (2026-12-02), when the fixed and moving
    # cameras still dipped 0.3-0.9% over clip frames 2-7 at all three places (gtave-005/021/022/029)
    preroll_steps = 15
    edition = launch.LEGACY
    exchange = EXCHANGE

    def __init__(self, settings=None):
        super().__init__(dict(DEFAULTS, **(settings or {})))
        self.sess = None
        self.hwnd = None
        self.subject_hidden = False
        self.frozen = False
        self.last_size = None
        self._parked_from = None
        self.min_step = MinStep(self.edition.exe)
        self.eye = EyeLock(self.edition.exe)
        self.eye_held = None       # what holding the eye answered (eye_lock), for the take's render settings
        self.dlss5 = OptiScalerLive(game_dir(self.name))   # DLSS 5, if installed there
        self.white_point = None    # DLSS 5's white point held for the take, if any
        self.kept = None           # what `keep` answered when the world was first held
        self.last_remove = None    # what `remove` last answered
        self.stream_wait = None    # how long the first pose waited for streaming (stream_wait_frames)
        self.crowd = None          # how many of our walkers `crowd` placed, and how many found no walkable ground
        self._crowd_args = None    # the last `crowd` command, to place them again if they vanished
        self.wind = None           # the wind speed (m/s) when the world was first held

    # --- lifecycle -------------------------------------------------------------------------
    def _running(self):
        try:
            mem.find_pid(self.edition.exe)
        except RuntimeError:
            return False
        return redlua.heartbeat_age(self.exchange) < 5

    def ensure_ready(self, restart=True):
        if self._running():
            return
        if not restart:
            raise AdapterError("%s is not running with capture_loader.lua (no heartbeat in %s)" % (self.edition.name, self.exchange))
        try:
            launch.start(self.exchange, CLIENT, ed=self.edition)
        except RuntimeError as e:
            raise AdapterError("game restart failed: %s" % e)

    def open(self):
        window.keep_awake()
        redlua.minimize_console()
        self.hwnd = window.find_game_window(mem.find_pid(self.edition.exe), self.edition.window_class)
        for _ in range(120):
            if not self.hwnd or window.focus(self.hwnd):
                break
            time.sleep(1.0)
        else:
            raise AdapterError("could not bring the game window to the front")
        if not window.set_client_size(self.hwnd, *CLIENT):
            raise AdapterError("the game window is %s, not %s" % (window.client_size(self.hwnd), CLIENT))
        if self.sess is None:
            # timeout_s counts from the session's open, retakes included: 12 h ended the pool's Legion Square take
            # at 11,250 of 20,980 shots (2026-12-07, a 6 h attempt, then a retake) and cannot hold a 14 h take
            # (Pillbox Hill street, 2.39 s per shot). idle_s still ends a session whose Python side is gone.
            self.sess = redlua.Session(self.exchange, SESSION_JOB, idle_s=900, timeout_s=72 * 3600, game=self.name)

    def close(self):
        if self.sess is not None:
            try:
                if self.frozen:
                    self.end_frozen()
            except Exception:
                pass
            self.sess.end()
            self.sess = None
        self.min_step.close()
        self.eye.close()

    def render_settings(self):
        out = {"window_client_size": window.client_size(self.hwnd), "frame_size": self.last_size,
               "reshade_preset": None, "settle_frames": self.settings["settle"],
               "freeze": "time scale 0, minimum step %g s" % self.settings["min_step"],
               "park_height_m": float(self.settings.get("park_height") or 0)}
        if self.white_point is not None:
            out["dlss5"] = {"white_point_held": self.white_point, "by": "OptiScaler DLSS 5 fork, WhitePointSource=0"}
        if self.kept:
            out["kept"] = {k: int(self.kept[k]) for k in ("kept_people", "kept_vehicles") if k in self.kept}
            out["kept"]["radius_m"] = float(self.settings["keep_radius"])
        if self.wind is not None:
            out["wind_speed_ms"] = self.wind
        if self.eye_held is not None:
            out["eye_lock"] = self.eye_held
        if self.stream_wait is not None:
            out["stream_wait"] = self.stream_wait
        if self.crowd:
            out["crowd"] = dict(self.crowd, radius_m=float(self.settings.get("crowd_radius") or 12))
        return out

    def _lock_white_point(self):
        """DLSS 5's automatic white point follows each view like an auto-exposure: hold what it
        settled on for the first shot (adapters/common/optiscaler_live.py). Nothing without DLSS 5."""
        if (self.settings.get("lock_white_point") and self.dlss5 is not None
                and os.path.exists(os.path.join(self.dlss5.folder, "OptiScaler.asi"))):
            self.white_point = self.dlss5.lock_white_point()

    def _unlock_white_point(self):
        if self.white_point is not None:
            self.white_point = None
            self.dlss5.unlock_white_point()

    # --- conventions -----------------------------------------------------------------------
    def rig_rotation(self, facing_deg):
        # Rig subject faces +Z, which A sends to game -Y; turn by facing + 180 so it faces
        # the game heading facing_deg.
        return _rz(facing_deg + 180.0) @ A

    def heading_basis(self, heading_deg):
        h = math.radians(heading_deg)
        return (-math.sin(h), math.cos(h), 0.0), (math.cos(h), math.sin(h), 0.0), (0.0, 0.0, 1.0)

    # --- the world ---------------------------------------------------------------------------
    def place_title(self, position):
        """The map zone's name at a point (zones.py: the hash of the zone's code), or None."""
        r = self.sess.cmd("place", "%.4f %.4f %.4f" % tuple(position[:3]))
        return zones.title(r.get("place_zone_hash"))

    def subject_state(self):
        st = self.sess.cmd("state")
        p = redlua.vec(st["player"])
        g = self.ground_point(p)
        return {"position": list(g), "facing_deg": float(st.get("player_heading", 0.0)), "clock": st.get("clock"),
                "title": self.place_title(g)}

    def go_to(self, position, facing_deg):
        r = self.sess.cmd("teleport", "%.4f %.4f %.4f %.4f 900 1" % (position[0], position[1], position[2], facing_deg),
                          timeout=180)
        if r.get("loaded") != "true":
            raise AdapterError("the scene did not load around %s" % (position,))
        self.sess.cmd("wait", 120)  # level of detail catches up
        # People and traffic stream in around a new spot over about 50 s (Vinewood Blvd, 2026-11-21:
        # 0 people within 15 m after 10 s, 5-6 after 50 s), even at the game's maximum density.
        # A crowd of walkers of our own adds people (12 within 12 m: 2 -> 14 within 15 m); the world
        # runs on so they spread out and the game's population settles before anything is frozen.
        self.sess.cmd("populate")
        n = int(self.settings.get("crowd") or 0)
        if n:
            self._crowd_args = "%d %.3f %.3f %.3f %.1f" % (n, position[0], position[1], position[2],
                                                           float(self.settings.get("crowd_radius") or 12))
            r = self.sess.cmd("crowd", self._crowd_args, timeout=60)
            self.crowd = {"asked": n, "placed": int(r.get("crowd") or 0), "no_walkable_ground": int(r.get("crowd_off_mesh") or 0)}
        time.sleep(float(self.settings.get("populate_s") or 0))

    def ground_point(self, position):
        g = self.sess.cmd("ground", "%.4f %.4f %.4f" % (position[0], position[1], position[2] + 2.0))
        z = float(g["ground_z"]) if g["ground_found"] == "true" else position[2] - 1.0
        return [float(position[0]), float(position[1]), z]

    def set_clock(self, hhmm):
        hh, mm = (int(v) for v in hhmm.split(":"))
        clock = self.sess.cmd("clock", hh, mm)["clock"]
        self.sess.cmd("wait", self.settings["clock_settle"])
        return clock

    def set_weather(self, name):
        """Changes to a weather type at once and keeps it (EXTRASUNNY, CLEAR, CLOUDS, OVERCAST, RAIN,
        THUNDER, FOGGY, SMOG, ...); "free" lets it change again."""
        if name.lower() == "free":
            return self.sess.cmd("weather", "free")["weather"]
        r = self.sess.cmd("weather", name)
        self.sess.cmd("wait", 30)
        st = self.sess.cmd("weather", "state")
        if st["weather_next"] != r["weather_hash"]:
            raise AdapterError("the weather did not change to %s (the game has %s)" % (name, st["weather_next"]))
        return r["weather"]

    def hide_subject(self, hidden):
        """Takes the player out of the scene: invisible, ignored by everyone and the police, no
        collision; with park_height > 0 also parked that high above, streaming kept at the spot."""
        self.sess.cmd("player_visible", 0 if hidden else 1)
        self.sess.cmd("ghost", 1 if hidden else 0)
        h = float(self.settings.get("park_height") or 0)
        if hidden and h > 0:
            x, y, z = redlua.vec(self.sess.cmd("state")["player"])
            gz = self.ground_point((x, y, z))[2]
            self._parked_from = (x, y, gz)
            self.sess.cmd("park", "%.3f %.3f %.3f" % (x, y, gz + 1.0 + h))
            self.sess.cmd("focus", "%.3f %.3f %.3f" % (x, y, gz))
        elif not hidden and self._parked_from:
            x, y, gz = self._parked_from
            self.sess.cmd("focus", "clear")
            self.sess.cmd("teleport", "%.3f %.3f %.3f 0 900 1" % (x, y, gz), timeout=180)
            self._parked_from = None
        self.subject_hidden = hidden

    def _pose(self, pos, right, fwd, up, vfov):
        pitch, roll, yaw = euler_from_axes(right, fwd, up)
        self.sess.cmd("pose", "%.6f %.6f %.6f %.6f %.6f %.6f %.6f" % (pos[0], pos[1], pos[2], pitch, roll, yaw, vfov))

    def view(self, pos, fwd, up, vfov_deg, path):
        right = np.cross(np.asarray(fwd, float), np.asarray(up, float))
        self._pose(pos, right, fwd, up, vfov_deg)
        self.sess.cmd("wait", 45)
        r = self.sess.cmd("capture", "view")
        shutil.move(self.sess.local(r["file"]), path)

    # --- frozen capture ----------------------------------------------------------------------
    def begin_frozen(self, first_shot):
        s = first_shot
        self._pose(s["pos"], s["right"], s["fwd"], s["up"], s["vfov_deg"])
        self.sess.cmd("wait", 60)
        self.sess.cmd("density", "0 0")   # no spawning or culling while frozen (see the module notes)
        if float(self.settings.get("keep_radius") or 0) > 0:
            # ...and no culling while it steps: the people and cars around the rig become the session's
            p = s["pos"]
            args = "%.3f %.3f %.3f %.1f" % (p[0], p[1], p[2], float(self.settings["keep_radius"]))
            mode, cap = int(self.settings.get("keep_mode") or 0), int(self.settings.get("keep_max") or 0)
            if mode or cap:     # probes only (redlua_fault_probe.py); a take sends the four numbers as before
                args += " %d %d" % (mode, cap)
            self.kept = self.sess.cmd("keep", args)
        if self.crowd:
            # our walkers set off before the hold: left to their wander in the area most stood still
            walking = int(self.sess.cmd("walk").get("walking") or 0)
            if self.crowd["placed"] and walking < self.crowd["placed"] / 2.0 and getattr(self, "_crowd_args", None):
                # ...if they are still there: after a restart mid-take none of the 9 placed at Legion
                # Square was left at the hold and the sweep had nobody within 40 m (QC round 4,
                # gtave-030, 2026-11-30). Placed again, and given 5 s to spread out
                r = self.sess.cmd("crowd", self._crowd_args, timeout=60)
                self.crowd["placed_again"] = int(r.get("crowd") or 0)
                self.crowd["vanished"] = self.crowd["placed"] - walking
                self.sess.cmd("wait", 300)
                walking = int(self.sess.cmd("walk").get("walking") or 0)
            self.crowd["walking"] = walking
            self.sess.cmd("wait", 30)
        try:
            # flags, palms and cloth move with the wind between clip frames (BACKLOG): on record
            self.wind = round(float(self.sess.cmd("wind")["wind_speed"]), 2)
        except Exception:
            self.wind = None
        self.sess.cmd("wait", 10)
        self.min_step.set(float(self.settings["min_step"]))
        self.sess.cmd("freeze", "timescale")
        self.frozen = True
        st = self.sess.cmd("wait", self.settings["first_settle"])
        if float(st["frame_time"]) > 10 * float(self.settings["min_step"]):
            raise AdapterError("the world is not frozen: frame time %s s at time scale 0" % st["frame_time"])
        # the first pose held until the streaming system has nothing left to load (stream_wait_frames)
        cap, waited = int(self.settings.get("stream_wait_frames") or 0), 0
        first = int(st.get("streaming", 0) or 0)
        while cap and int(st.get("streaming", 0) or 0) > 0 and waited < cap:
            st = self.sess.cmd("wait", 20)
            waited += 20
        self.stream_wait = {"frames": waited, "pending_first": first, "pending_last": int(st.get("streaming", 0) or 0)}
        self._lock_white_point()
        if self.settings.get("eye_lock"):
            # the eye held where it adapted at the first pose until the hold ends (eyelock.py)
            try:
                self.eye_held = self.eye.hold()
            except (RuntimeError, OSError) as e:
                self.eye_held = {"held": False, "error": str(e)[:200]}
                print("eye_lock: not held: %s" % e, flush=True)

    def set_camera(self, shot):
        self._pose(shot["pos"], shot["right"], shot["fwd"], shot["up"], shot["vfov_deg"])

    def capture(self, path, settle):
        r = self.sess.cmd("shoot", int(settle or self.settings["settle"]), "shot", timeout=60)
        shutil.move(self.sess.local(r["file"]), path)
        self.last_size = [int(r["width"]), int(r["height"])]
        return {"width": int(r["width"]), "height": int(r["height"]), "rendered_pos": r["rendered_pos"],
                "rendered_rot": r["rendered_rot"], "rendered_fov": r["rendered_fov"], "game_timer": int(r["game_timer"]),
                "player_pos": r["player"], "streaming": int(r.get("streaming", 0) or 0),
                "health": {"problems": self._problems(r)}}

    def advance(self, seconds):
        """Exactly `seconds` of world time: n frames of seconds / n each (about 0.5 ms), at time
        scale 0 with the minimum step set to that, between two pauses (no frame runs while the step
        size is being changed). The real frame rate and its hitches do not enter."""
        n = max(1, int(round(seconds / float(self.settings["step_frame_s"]))))
        self.sess.cmd("pause", 1)
        try:
            self.min_step.set(seconds / n)
            r = self.sess.cmd("frames", n, timeout=120)
        finally:
            self.min_step.set(float(self.settings["min_step"]))
            self.sess.cmd("pause", 0)
        if int(r["frames_run"]) != n:
            raise AdapterError("a time step ran %s frames instead of %d" % (r["frames_run"], n))
        return {"advanced_s": float(r["advanced_s"]), "ticks": n, "timer_ms": int(r["timer_ms"])}

    def instant(self):
        """The game timer. It does not count the frozen world's steps (they run at time scale 0), so
        frozen frames are checked by their frame time instead (_problems: world not frozen)."""
        return int(self.sess.cmd("state")["game_timer"])

    def screen_grab(self):
        return window.grab(self.hwnd) if self.hwnd else None

    KEYS = {"F13": (0x7C, 0x64), "F14": (0x7D, 0x65), "F15": (0x7E, 0x66), "F16": (0x7F, 0x67), "F17": (0x80, 0x68),
            "F18": (0x81, 0x69)}

    def press_key(self, key):
        vk, scan = self.KEYS[key]
        if self.hwnd and not window.is_foreground(self.hwnd):
            window.focus(self.hwnd)   # another window took the front (a dialog, another session's tool)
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
        if self.frozen and (st.get("frozen") != "1" or float(st.get("frame_time", 0)) > 100 * float(self.settings["min_step"])):
            problems.append("world not frozen")
        return problems

    def health(self):
        return {"problems": self._problems(self.sess.cmd("state"))}

    def recover(self):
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
        """Line probes against terrain, buildings, objects and foliage (not people or vehicles).
        Returns (hit bool N, points N x 3, normals N x 3)."""
        starts, ends = np.asarray(starts, float), np.asarray(ends, float)
        inp, outp = os.path.join(self.exchange, "rays_in.txt"), os.path.join(self.exchange, "rays_out.txt")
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
        """People, animals and vehicles within radius, as oriented boxes from their models'
        dimensions (capture/obstacles.py)."""
        st = self.sess.cmd("obstacles", "%.3f %.3f %.3f %.3f" % (center[0], center[1], center[2], radius), timeout=60)
        out = []
        for n in range(1, int(st.get("obstacle_count", 0)) + 1):
            kind, owned, c, r, f, u, half = st["o%d" % n].split("|")
            v = lambda s: [float(x) for x in s.split()]  # noqa: E731
            out.append({"id": n, "kind": kind, "owned": owned == "1", "center": v(c), "axes": [v(r), v(f), v(u)],
                        "half": v(half), "approx": "model"})
        return out

    def remove_obstacles(self, ids):
        if not ids:
            return {"removed": 0, "skipped": []}
        r = self.sess.cmd("remove", " ".join(str(i) for i in ids))
        self.last_remove = r      # with skipped_why: what made each skipped entry the game's (probes read it)
        return {"removed": int(r.get("removed", 0)), "skipped": [int(v) for v in r.get("skipped", "").split(",") if v]}

    def end_frozen(self):
        try:
            self.sess.cmd("unfreeze")
            self.sess.cmd("density", "off")
        finally:
            self.frozen = False
            self.min_step.restore()
            self.eye.release()
            self._unlock_white_point()


class GTAVEnhancedAdapter(GTAVAdapter):
    """GTA V Enhanced (Direct3D 12, DLSS, ray tracing): the same natives through Script Hook V, its
    own exe, Steam app and exchange folder. Its install puts Ultimate ASI Loader in as
    xinput1_4.dll (GTA5_Enhanced.exe does not load dinput8.dll at start, so Script Hook V's own
    loader never runs) and keeps ReShade's config outside the game folder, which Enhanced locks."""
    name = "gtave"
    edition = launch.ENHANCED
    exchange = EXCHANGE_ENHANCED
    capabilities = GTAVAdapter.capabilities | {"ray_tracing_switch", "dlss_mode_switch"}

    def set_ray_tracing(self, on, log=print):
        """The game's ray tracing on or off, live, through its settings menu (settings_menu.py),
        also while frozen; True if it changed."""
        return self._after_menu(settings_menu.set_ray_tracing(self.hwnd, on, log=log))

    def set_dlss_mode(self, mode, log=print):
        """The game's DLSS mode (quality, dlaa, balanced, performance), live, through its settings
        menu, also while frozen; True if it changed."""
        return self._after_menu(settings_menu.set_dlss_mode(self.hwnd, mode, log=log))

    def _after_menu(self, changed):
        if changed and self.frozen:
            # the pause menu paused and resumed the game: hold the world again and check it is held
            self.sess.cmd("freeze", "timescale")
            st = self.sess.cmd("wait", 60)
            if float(st["frame_time"]) > 10 * float(self.settings["min_step"]):
                raise AdapterError("the world is not frozen after the settings menu: frame time %s s" % st["frame_time"])
        return changed
