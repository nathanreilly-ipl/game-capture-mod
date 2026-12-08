# Visual checks: what can go wrong in a capture, how to see it, how to fix it

A capture stands in for footage from real cameras (AGENTS.md section 1). Two kinds of fault spoil
it, and every game so far has had some of each:

- **Rendering faults**: the picture is not what a real camera would show of that instant: noise,
  exposure that moves, effects that differ per camera, history from another view, things on screen.
- **Scene faults**: the scene does not behave like a real one over the capture: a held instant
  that creeps, people who vanish, pop in, glide or react to the hidden player, cloth or foliage that
  vibrates, geometry that switches detail, screens or skies that time-lapse.

This file is the list to go through for every new game, and after every change to visual
settings, mods or an adapter's method: each fault with what it looks like, how to check it (the
tool or probe and the number to read), and what each game does about it, with dates and numbers.
BACKLOG.md holds the faults still open ("Top priority now: visual faults in the CoreWeave takes");
tick them there.

## The tools

All under `tools/` are game-agnostic: they read a take's files, or drive any game through its
adapter (`capture/adapter.py`). Run them with `uv run --project . python tools/<tool>.py`.

The QC loop's reviewers (`docs/QC_LOOP.md`) run the ones that read a take's files, on the data a
round sends; the live ones need the game and stay with the capturing machine. The last column says
which of the loop's categories each tool serves: geometry, lighting or NPC, each for continuity
(C) or accuracy (A).

| tool | reads | measures | catches | QC categories |
|---|---|---|---|---|
| `hold_step_check.py --game G --location L` | the game, live | (1) each view captured repeatedly in a held world: per-pixel spread (`share_std_over_4/12`, map); (2) 1/fps time steps, each view captured twice per step: flicker over the steps (`roughness`, `share_over_12`, map), change within one step (`within_step_diff`), `exposure_drift`, the game's step sizes; (3) a census of people, animals and vehicles at every step, matched by position (who left or arrived). `--shots <take>/shots.json --cameras ...` uses a take's own cameras; `--key`/`--key-after` press a key first and last (a ReShade preset); `--set k=v` an adapter setting; `--clock`, `--weather` | noise, real-time animation, exposure moving, flicker caused by steps, history settling after a step, people vanishing or popping in | live: lighting C, geometry C, NPC C |
| `temporal_flicker.py <take>` | a take's raw frames | per camera over its clip frames: `roughness`, `share_over_12`, `brightness_jitter`, `first_step_ratio`, `exposure_drift` (whole-frame brightness against clip frame 1 from the pixels that hardly change), `brightness_steps` and `brightness_step_flags` (a step over 0.3 levels and 3x the median; a moving camera's steps over the pixels each two clip frames share, since 2026-12-05: before, every moving camera read a 3-6 level step into clip frame 2 that its pictures do not have), `brightness_blips` (fixed cameras: a single clip frame over 0.3 levels off the clip's median while its neighbours are not), `pops` (a region that jumps in one step while calm before, after and around it), `glitches` (fixed cameras: a region wrong for one clip frame only, differing from both neighbours by over 24 levels while they agree; pops leave these out; since 2026-12-05), maps; `--size 960x540` finds small pops | flicker in multi-frame takes, exposure drift or a flash at the start, pops (vanishing people, LOD switches, shadows switching), time-lapsing screens | take: lighting C, geometry C, NPC C |
| `camera_brightness.py <take> [<take> ...] [--off 0.02] [--blip 2] [--json]` | a take's capture_log.jsonl only (seconds for 20,000 shots) | per fixed camera (the same rendered pose at 3 or more clip frames), each shot's whole-frame luminance against the camera's own median over the take: `off_share` (shots more than 2% off), `worst` (camera, clip frame), `frames_most_off`, `by_frame` (the median over cameras against clip frame 1), `blips` (one shot 2 levels or more off its neighbouring clip frames while they agree); since 2026-12-06 | an eye re-adapting through a clip frame's many views in some cameras only, which the median over cameras hides (B1); one-shot exposure blips. Whole-frame: a walker filling part of a view moves it too, so open the frames | take: lighting C |
| `region_series.py <take> <camera> <x,y,w,h> [--out DIR]` | a take's raw frames | one region's mean, RGB and dark share per clip frame, its steps and a strip of the crops | following a board, an awning or a bush through a clip | take: lighting C, geometry C |
| `sweep_flicker.py <take> [--warp] [--camera NAME]` | a take's raw frames (and shots.json for `--warp`) | along a sweep at one instant: each pose against its neighbours' average; `--warp` first turns each neighbour into this pose's view by the rotation between the cameras, so what is left is parallax and flicker (Electors' Square: roughness 16.1, warped 13.0); `--camera` measures one sweep of a take that holds several (the pool's multirig takes: 12 sweeps of 345 poses beside the cameras filmed over time) | exposure re-adapting per view, noise, real-time animation, anything that differs between cameras of one instant | take: lighting C and A (noise), geometry C |
| `vignette_check.py --game G --location L` | the game, live | the same patch of scene at the centre of a held view and with the camera turned so it lands near each corner (`live_ratio`, 1.0 = same) | vignettes and any other darkening or brightening by position on screen | live: lighting A |
| `exposure_check.py --game G --location L` | the game, live | a target view after holding the camera on bright and dark views | auto-exposure that re-adapts per view | live: lighting C |
| `clip_strip.py <take> <camera> <out.jpg> [--crop x,y,w,h] [--diff]` | a take's raw frames | one camera's clip frames side by side, a crop of them; `--diff` puts each frame's difference to the one before (x6) under it | looking at what the numbers point to (the pop boxes are crops) | take: all six (evidence) |
| `compare_sheets.py`, `preset_ab.py`, `upscaler_ab.py`, `upscaler_sweep.py`, `dlss5_skin_sweep.py` | the game, live | settings side by side at one frozen instant, with FLIP maps | what a visual setting changes, and whether it differs between views | live: lighting A |
| `frame_report.py` | a job's frames | contact sheet and pairwise differences | a quick look | take: all six (overview) |
| `qc_round.py <game> <round> [--upload]` | the capturing machine's takes | builds a QC round (docs/QC_LOOP.md step 3): per take the logs, full-resolution JPEG frames (every camera at every clip frame; a near sweep's every 6th pose and the poses around flagged ones), preview videos, sheets, temporal/sweep_flicker reports on the full take, and manifest.json | nothing itself: what reviewers get | all six (data) |
| `npc_tracks.py <take>` | a take's npc_tracks.jsonl (the obstacle list at every clip frame, since 2026-11-25) and take.json | each person, animal and vehicle near the rig linked through the clip frames: speed per step; flags teleports, jerks (speed changing faster than a body can), dead stops, lifts (flung, flying, a cart lifting off; a rise along the ground, no steeper than 0.35 over the path meanwhile and at most 0.1 m a clip frame, is a climb kept on the track, not a lift, since 2026-12-05), sharp turns, popping in or out inside the reach, people inside each other (`overlaps`: centres under 0.5 m apart), and, listed not flagged, `contacts`: pairs whose body boxes intersect (frames, closest centres, depth), which tie a picture of one person inside another to the tracks when `overlaps` is empty (since 2026-12-04, witcher3-047), and coming within 2 m of the hidden player's parked spot (in 3D, from the body's height span, since 2026-12-04); with shots.json, `close_to_camera`: anything in a camera's view nearer than 1.5 m, and on every flag `seen_by`: the cameras whose view holds the track's box at that clip frame (frustum only; empty: on screen nowhere, since 2026-12-05, witcher3-050); `events`: who entered or left the list per clip frame, at the reach's edge (walking in or out) or inside it (a spawn or despawn: flagged as a pop); a top-down map; `--draw near_temporal_00,...`: every box projected onto that camera's frames with its track's name and distance; with `--tracks n:68,n:38` those tracks alone, their projected centre printed per clip frame, and a sheet of crops around them over the take: to tell a listed person behind something from one not drawn (since 2026-12-07) | NPCs teleporting, gliding, stopping or reacting to the hidden player; things flung by physics | take: NPC C and A, geometry C |
| `qc_evidence.py <take>` | a take's frames and logs | timestamps.md (game time per shot and per clip frame: still within one, 1/fps between), per camera a strip of every clip frame and of the differences between neighbours (x6), crops around temporal_flicker's pops, a sweep's flagged poses with their neighbours and what neither has | where to look, and the frames that show it | take: all six (evidence) |
| `take_frames.py` | a take folder | where a logged frame is: the log's file, or the same stem as .jpg/.png (a QC round); `logged()`: the log with a shot several cameras share (an ST-DM moving camera's clip frame 1 is temporal camera 00's shot) listed for each | used by the tools above, so they run on a round's JPEG frames | (helper) |
| `take_pose_change.py <take> [--cameras A,B] [--crops N]` | a take's frames, npc_tracks.jsonl, shots.json | per still person (path under 0.05 m) and fixed camera: how much the person's box changes between clip frames and over the clip against the picture's floor outside every box; lists bodies that did not change as frozen, with crops (it does not know walls: look at the crops) | people at rest frozen while walkers walk (E9) | take: NPC C |

Also: every take's `capture_log.jsonl` (each shot's game clock, rendered pose and field of view,
picture saturation and brightness, health problems), `steps.jsonl` (each time step: world time
advanced, frames), `take.json` (render settings: exposure lock, clock rate, people kept, wind;
obstructions, QC) and its sheets (`sweep.png`, `time.png`, `ring.png`). Per-game probes
(`adapters/<game>/probes/`) find a method in the first place: freeze, geometry, settle, noise,
clock, step clock, step exposure, exposure range. To try engine calls in a running game:
`python -m adapters.common.redlua_eval --game rdr2|gtave "<lua>"` (RedLua games),
`python -m adapters.cyberpunk.probes.repl "<lua>"` (Cyberpunk).

## The routine for a new game, or after a change

At three or more kinds of place (dense city with screens and signs, open land with foliage, water
or night), at the location's clock:

1. `hold_step_check.py` (about 10 minutes per place), with the take's own cameras once a take
   exists (`--shots`). Read: held `share_std_over_12` (about 0), `held_instant_moved` (false), the
   step sizes (1/fps, all of them), `within_step_diff` against `roughness` (roughness near
   within-step means the steps add only noise; well above it means something moves wrongly between
   steps: look at the map and the sheet), `exposure_drift` (1.00 within about 0.01), and the census
   (nobody leaves or arrives near the rig).
2. `vignette_check.py --game` once per game and visual set (live_ratio near 1.0 in every corner)
   and `exposure_check.py` (the target comes back to its own brightness).
3. A near sweep (`submit --cameras "H_near_sweep_t000"`), then `sweep_flicker.py`. Watch the video.
4. A 30-clip-frame take (`submit --last-frame 30 --cameras "H_near_moving,H_near_temporal_00,H_near_temporal_16"`),
   then `temporal_flicker.py` (and `--size 960x540` for small pops far away). Watch the three
   videos: the fixed cameras show flicker, pops and drift; the moving camera shows gliding and
   jumps. Look at what the numbers point to with `clip_strip.py`.
5. Read `capture_log.jsonl`: the game clock must not change within a clip frame; and `steps.jsonl`.

Numbers measured so far (fixed cameras of 30-clip-frame takes, `temporal_flicker.py` at 480x270,
CoreWeave, 2026-11-23/24): roughness 0.2-0.6 where nothing is wrong (GTA V Legion Square
0.21-0.28, RDR2 after its fixes 0.23-0.63, Cyberpunk after its fix 0.40-0.47, GTA V Vinewood 0.39-0.53
with walkers); 1.1-1.6 with Cyberpunk's real-time clock time-lapsing (Badlands 1.33-1.59, 2.2-2.9%
of pixels over 12). On the PC (2026-11-24, 8-camera rings over 30 clip frames of 2026-11-23): The
Witcher 3 at Hierarch Square 0.54-0.75 (path tracing's noise and a crowd; exposure within 0.2%, no
pops); Kingdom Come: Deliverance at Rattay pillory 0.42-0.97, the cameras with a grass patch in
view at the top (see E6, B2). Compare a place only with itself, and only with the same people
about (see Pitfalls).

Before 2026-11-24 the take loop let an adapter's fields replace its own in `capture_log.jsonl`:
The Witcher 3's and Kingdom Come's logs have the game's frame counter as `frame` instead of the clip
frame. `temporal_flicker.py` and `clip_strip.py` read the clip frame from the shot's name
(`t<frame>_...`), which is right for every take.

## Pitfalls when measuring

- **Walkers and traffic** make roughness and brightness move: a carriage through a fixed camera
  raised its roughness from 0.4 to 3.7 (RDR2 Saint Denis). Read the flicker map before the number;
  use `exposure_drift` (static pixels only) rather than mean brightness.
- **A median of per-pixel ratios cannot see small changes**: whole-number pixels stay equal and
  the median stays 1.0. `exposure_drift` uses the ratio of means over the static pixels.
- **Returning to a view proves nothing about an exposure lock**: an exposure that follows the view
  comes back to the same value too. Check that the target is unchanged *right after* a bright or a
  dark view (`exposure_check.py`).
- **A game's own weather and clock change between runs**: the same view measured 45, 70 and 94 in
  RDR2 an hour apart. Set clock and weather (`--clock`, `--weather`), and compare runs made one after
  the other.
- **The probe and the take differ**: a check that runs clean is not the take. When the take shows a
  fault the check does not, rerun the take (RDR2's lakeshore drift went from -11% to -1% on a retake
  before any fix; its 3% start drift shows only in takes).
- **Heavy script work can crash the script layer**: GTA V's RedLua faulted (`lua51.dll+0x5C83`,
  `+0x5DDE`) during `hold_step_check.py`'s census four times on 2026-11-23/24, with and without
  `keep`; with `--radius 0` (no census) the same check ran through. The worker restarts the game, a
  probe does not.

## Catalogue

Each entry: what it looks like; how to check; what each game does about it. "Open" items are in
BACKLOG.md.

### A. The held instant and the time steps

**A1. The world creeps in a "held" world.** People, vehicles, foliage, water still move a little
while one instant is captured, so cameras of one clip frame disagree.
Check: the game clock per shot in `capture_log.jsonl`; `hold_step_check.py` (`held_instant_moved`,
held spread); the game's freeze probe (people's positions over 240-480 frames).
Games: RDR2 and GTA V's time scale 0 still steps about 0.33 ms per frame (a 48-minute take would
move two minutes): RDR2 uses the photo-mode freeze (0.000 m over 480 frames), GTA V writes the
engine's minimum step to 1e-7 s (`adapters/gtav/timestep.py`); Cyberpunk holds with a time dilation
of 1e-7 (0.000 m over 480 frames, 113 people). A step or clock of exactly 0 crashed GTA V and made
Cyberpunk quit: hold just above the minimum. Kingdom Come: Deliverance holds exactly at `t_Scale 0`,
but its own timer (`GetCurrTime`) creeps while nothing moves (5.9 ms over 420 s held, no person
moving 0.1 mm): a game clock that moves does not prove the world moves; its take log uses the
script's own world clock (PC session, 2026-11-24).

**A2. Time steps that are not 1/fps.** Motion between clip frames is uneven.
Check: `steps.jsonl` (`advanced_s`), `hold_step_check.py` (the steps it prints).
Games: GTA V steps exactly (67 frames of 0.5 ms between two pauses); Kingdom Come: Deliverance in
8 even frames (`t_FixedStep` 1/240 s with `t_Smoothing 0`; with smoothing on, frames ramped up
after a hold), 33.3330 ms; RDR2 sums frame times at a
reduced time scale: 28-36 ms per 1/30 s step (open); Cyberpunk's `step` 33.331-33.333 ms (it
overshot to 34-43 ms until its pacing allowed for the one-frame delay of a clock change).

**A3. Things on the real-time clock change within an instant.** Video screens, ads, holograms,
blinking lights and some shader animations run on the clock the game's code reads, which no freeze
holds; they differ between cameras of one clip frame.
Check: the held spread map of `hold_step_check.py` (bright spots on screens), `sweep_flicker.py`
(brightness jitter, a screen changing along the sweep), the game's clock probe.
Games: Cyberpunk: our clock plug-in (`addons/clock`) slows the exe's and Bink's clocks to 1/5,000
while held (varying pixels 0.13% to 0.008%, Cherry Blossom Market, 2026-11-22) and devices within
60 m are switched off. RDR2 and GTA V: none found so far.

**A4. Things on the real-time clock time-lapse between clip frames.** Screens change picture every
clip frame, foliage thrashes, people moonwalk (legs cycling, body hardly moving), shadows of moving
foliage flicker: what the clock drives runs many times faster than the world between clip frames.
Check: `temporal_flicker.py` (high roughness on foliage and screens, pops on screens),
`hold_step_check.py` (roughness well above `within_step_diff`), the game's step clock probe; watch
walkers in the moving camera.
Games: Cyberpunk, found 2026-11-23: a time step released the clock plug-in to full speed for the
1-2 s of real time a step takes, so the clock moved 1.67 s per 1/30 s step
(`probes/step_clock_probe.py`). The game's frame time follows the hooked clock, so a step now
leaves the dilation at 1 and slows the clock alone (session command `step`): the clock moves 33-40
ms per step. Badlands retake: fixed cameras roughness 1.33/1.59 to 0.40/0.47, pixels over 12
2.2%/2.9% to 0.03%/0.11%; Kabuki retake: a sign that changed picture every few clip frames shows one
picture; a walker takes half a stride over 15 steps, as walking does.
A held clock that still creeps runs screens ahead of the world by its creep over a clip frame's real
time: Cyberpunk's held clock at 1/5,000 moved about 15 ms in the 76 s a clip frame of three cameras
holds, so the Champaradise ad at the Cherry Blossom Market typed at 1.46x (QC round 10, cyberpunk-064).
A step now takes the creep off the next step's clock (setting `clock_carry`; `probes/clock_carry_probe.py`:
clock per step over world 1.148 -> 0.935, 1.000 expected with readings scattering 0.1, 2026-12-05).
A part of a switched-off device that still animates flickers from step to step: Cyberpunk's fast-travel
terminal (DataTerm) at the Cherry Blossom Market, off, kept a cyan bar on its top whose brightness jumped
every 1/30 s step and lit the machine with it (QC round 18, cyberpunk-106; camera 00's bar G 102-212 over 30
clip frames, the views of one clip frame agreeing). The bar is one chunk of the body mesh; the adapter takes
that chunk off while the world is held (setting `chunk_cut`, by mesh hash and chunk index; since
2026-12-08): a replay of the clip, the bar's pixels 102.3-211.8 -> 33.6-34.7, no pixel of the terminal
varying over 12 (0.073% before). Check: `tools/clip_strip.py <clip> <camera> out.jpg --crop ...` on the
device over the clip frames.

**A5. The game's clock of day runs faster than real time.** The sky, sun and clouds, and the light
they cast, move many times faster between clip frames than the world: whole-frame brightness drifts
over a take, shadows switch.
Check: `exposure_drift` in `hold_step_check.py` (over 30 steps, at the take's cameras) and
`temporal_flicker.py`; the game's clock rate (RDR2 and GTA V: `GET_MILLISECONDS_PER_GAME_MINUTE`).
Games: RDR2 runs 2000 ms per game minute (30x real time): each 1/30 s step moved the sky by a
second, frames drifted 3-9% over 30 clip frames at Saint Denis and 11% at the lakeshore; at real
time (60000) 0.1-0.7% (2026-11-24). Takes now run the clock at real time (`clock_ms_per_minute`,
session command `clockrate`) and give the rate back. GTA V: its clock runs at the same rate but
the light does not move with it over a clip: exposure drift 1.000 on both fixed cameras over 30
steps at Vinewood (2026-11-24); nothing done. Cyberpunk: not measured.

**A6. Cloth, flags, foliage or particles that vibrate or kick.** A flag or plant jitters from clip
frame to clip frame instead of moving smoothly: wind on cloth stepped at 1/30 s, a simulation on its
own clock, or a cloth solver kicked by uneven frame times within a step.
Check: the held spread map with the thing in view (black there means it holds); the step flicker
map and `clip_strip.py` on it; compare steps made of different frame sizes (`--set step_frame_s=`).
Games: GTA V, a banner at Legion Square: still in a held world; across steps it swings with the
wind (12 m/s: roughness 2.05 with 67 frames of 0.5 ms per step, 4.26 with 4 of 8.3 ms; with light
wind it hardly moved); takes record the wind (open: hold it lower or not). The Witcher 3 (PC
session, 2026-11-24): steps that shrank to microsecond frames kicked the cloth solver (an awning
9-12 levels per step and growing); even frames per step fixed it (2.3 against 1.5 with the world
running unbroken). Cyberpunk's `step` also ends on small frames: no kick seen so far, cloth not
aimed at (open). Kingdom Come: Deliverance steps in even frames, so it cannot kick that way; a
kick on resuming from the hold was not looked for. RDR2: rain splashes in a Rhodes puddle may run fast (open, no reference).

**A7. Camera-dependent state laid out on the tick.** Some games lay out world state around the
camera on their simulation tick, not on a rendered frame (The Witcher 3: the water, around the
camera's position). In a held world each camera then sees that state as laid out for wherever the
camera stood during the last time step; if that pose differs between the pre-roll and the clip's
steps, one camera changes at the first step only (first_step_ratio over 1.5 on a fixed camera, a band
in its 1->2 difference map).
Check: step from two poses alternately and capture a third (`adapters/witcher3/probes/step_view_probe.py`).
Games: The Witcher 3 (2026-12-04, QC fixer, witcher3-023): every step of a take from one pose, the
mean of the take's camera positions (setting `step_from`); first_step_ratio of the Novigrad Docks
clip 1.69 -> 1.24 (camera 00), 1.68 -> 0.98 (camera 16), the water band 3.81 -> 0.74. Other games:
not looked for.

### B. Exposure and tone

**B1. Auto-exposure that re-adapts per view.** Whole-frame brightness jumps between cameras of
one instant.
Check: `exposure_check.py` (the target right after a bright and a dark view); `sweep_flicker.py`
brightness jitter; `hold_step_check.py` brightness per step with several views.
Games: Cyberpunk re-adapts per view: forced average luminance bisected to match the first shot
(jitter along a sweep 2.12 to 0.45) until 2026-12-02, when it had a floor (B3); now auto-exposure
settled on the median-bright of 7 of the take's views and held by the held real-time clock
(`lock_exposure` "meter": drift 1.0003/0.9997 over 15 steps at Badlands). RDR2: the photo-mode lock holds (target
71.58, 73.9 right after the sky, 71.58 later, 71.62 after a dark view; 2026-11-24), but only until
the first time step: the photo mode's defreeze drops it, and from then on the eye of the held world
adapts frame by frame to the views shot. Saint Denis plaza, 2026-12-05
(`adapters/rdr2/probes/step_exposure_probe.py` through the take's clip-frame-1 views at 40 ticks):
no step since the lock 48.49 -> 48.48 over 200 views; after 5 steps 48.13 -> 41.24 over 100 views,
-23% over 732; per frame, not per cut (10 ticks a view -1.2, 120 ticks -8.8 per 50 views);
RealityFX off the same. The short checks missed it: held at one view nothing moves (45.55 +- 0.03
over 150 s), and the eye moves too little in 40 ticks after a bright view to show. It was capture
QC's frame-1 flash and the 8-20% drift of the fixed cameras (plaza, theater and Valentine takes of
2026-12-04). Fixed the same day: the adapter takes the lock again after every step, once (a relock
before every pose leaked: 48.48 -> 38.63 over 200 views); through the adapter, after 45 pre-roll
steps 48.22 -> 48.22 over 200 views and 48.24 after 327 more. The first take with it (Valentine farm
track, 2026-12-05, 126 fixed cameras over 120 clip frames, `temporal_flicker.py`): drift at most 0.47
levels of 255, the first step at most 0.11, the largest step 0.26, against 11-29, 0.44-1.66 (median)
and 6-11 in three takes of the day before. A take's check: `sweeptrace` and
`steplock` in the probe; `exposure_by_frame` in `temporal_flicker.py` over a retake. GTA V adapts
slowly even in a held world: a view came back 0.4 levels brighter after 67 frames on a brighter
view, and cycling three views over steps moved the frame 1.2-1.4 levels (Vinewood, 2026-11-23,
`adapters/gtav/probes/step_exposure_probe.py`); `SET_EXPOSURETWEAK` did not hold it (open). The pool's
Vespucci Beach park take (2026-12-05): every camera brightens within a held clip frame (0.931 -> 0.942 of clip
frame 1 over 130 shots, about 0.99 by the end of a 30-minute sweep) and darkens 1-2% at each step, so the fixed
cameras sit 6.5% darker than at clip frame 1 and jump 8-10 levels after each sweep (clip frames 2, 53, 104),
then fade back over five clip frames; the Venice take of the same day has none, Vinewood's swings 0.81-1.04.
It needs many views between steps: held sweeps, 3-minute holds at one view and steps between single views
left the frame within 0.3 levels, while a take-like run of 63 fixed cameras a clip frame fell to 0.986 in
three (`adapters/gtav/probes/adaptation_probe.py`, 2026-12-06), and a real 10-clip-frame take of the 126 fixed
cameras to 0.941. Fixed the same day: the adapter holds the eye from the hold to its end (`eye_lock`,
`adapters/gtav/eyelock.py`: `Adaptation.min.step.size`, `.max.step.size`, `.step.size.mult` written 0 in the
visual settings table and their two live copies): the same take held 1.0000-1.0001, every camera within
0.15%. The median over cameras is not enough: the pool's Venice arcade walk (2026-12-06, without the lock) kept
it within 0.2% of clip frame 1 while 44 of its 126 cameras dipped 2-6% at clip frames 1-2, 53 and 104, after
each sweep. Measured per camera against its own median (`tools/camera_brightness.py`), the pool's takes without
the lock had 1.3% of their fixed-camera shots more than 2% off (arcade walk, worst 6.4%), 7.6% (Vespucci Beach
park, worst 7.5%, all 126 cameras after each sweep) and 24.6% (Vinewood, worst 16.7%); the first three pool
takes with it (2026-12-06/07, 120 clip frames, 20,980 shots over about 9.5 hours each, three long sweeps,
`eye_lock` held at 9 places), of 15,120 shots each: Vespucci sidewalk corner 0.0% (worst 1.9%, far_freecam_11 at
clip frame 119; the median over cameras 0.9985-1.0000 of clip frame 1), Textile City sidewalk 0.1% (worst 2.2%:
one or two far cameras in clip frames 113-120, something passing, not the eye), Pillbox intersection corner 0.0%
(worst 0.7%); no one-shot blips of 2 levels in any. Check a GTA V take:
`tools/camera_brightness.py <take>` (`off_share` about 0, no clip frames with many cameras off after the sweep
frames); `eye_lock` with `held` true in the take's render settings (it logs "eye_lock: not held" when it fails).

**B2. Exposure that drifts over a take, or a flash at the start.** The first clip frames are
brighter or darker and the rest converge, or it keeps drifting.
Check: `exposure_drift` and `exposure_by_frame` in `temporal_flicker.py`; `first_step_ratio`; a drift
that settles after a few frames is something converging, one that goes on is the light changing
(A5).
Games: RDR2: the lakeshore's "white flash" (-11%) was the clock (A5). Left, with the clock at real
time: a smooth 2-4% over the first 10 clip frames in takes at Saint Denis and Rhodes, up or down,
not seen in `hold_step_check.py` at the same place; ruled out: the obstacle checks, the order of
the cameras, the view showing during a step, an eye not yet adapted at the lock, a clock jump;
a pre-roll turned it around. Most likely the lock dropped at every step (B1, fixed 2026-12-05):
`hold_step_check.py` shows few views between steps, a take many; to be confirmed on a retake. Kingdom Come: Deliverance (Rattay pillory ring, measured
2026-11-24): every camera 1.1-2.8% brighter from clip frame 2 to 11, then flat to 0.1%; the same
rise on all eight cameras, so the exposure: its eye adapts on game time, which a hold stops (so
`exposure_check.py` in a held world saw nothing) and each step runs, towards whatever view is
rendered during the step, from the player's view it had adapted to before the hold. Now the camera
is at the take's first pose while the world still runs, and every step renders that pose
(`step_view`): the retaken ring stays within 0.4% over its 30 clip frames. Not everywhere: at Sasau
bridge (CoreWeave node, noon, 2026-11-24) the fixed cameras still rose 2.75% and 1.8% almost evenly
over the whole clip, the eye too slow to arrive in the 2 s run before the hold (Talmberg, the same
day: within 0.2%; the node's Rattay retake 1.006 and 1.012, from 1.062 and 1.048 before the fix).
So the adapter now also holds the eye from the hold to the end of the take (`eye_lock`,
`r_HDREyeAdaptationSpeed 0`) and lets it adapt ten times faster in the run before
(`eye_run_speed 30`). At Sasau (`adapters/kcd/probes/eye_run_probe.py`): 2 s at the game's speed
left a frame 15-25 levels from adapted, 2 s at 30 arrived; at 0 a view stayed within 0.1 levels
through 30 steps and did not re-adapt after bright or dark views. The three node takes retaken with
the lock (2026-11-24/25, fixed cameras 00 and 16):
- Sasau: 1.0033 and 1.0064 (were 1.0275 and 1.0177).
- Rattay: 0.9984 and 1.0009.
- Talmberg: 1.0302 and 1.0254 (were 1.0019 and 1.0007). This is not the eye: the frame brightens
  by a nearly constant +2.5 levels at every brightness, shadows included, smoothly over the clip.
  That looks like light added in the scene (voxel GI or ambient light still settling while the
  world runs during the steps), which the eye's adaptation hid before the lock. Open (CoreWeave,
  with the KCD look).
A moving camera's brightness drift over a clip is told from exposure by capturing its poses of two
clip frames at one held instant, in interleaved order (`adapters/witcher3/probes/view_hold_probe.py`):
if the held poses show the same fall, it is the view, not the exposure. The Witcher 3, Novigrad Docks,
2026-12-04 (witcher3-038): poses of clip frames 4 and 12 read 88.38 -> 85.75 held against
88.90 -> 85.89 in the take, repeats within 0.003: the view.

**B3. An exposure lock with a floor.** Cyberpunk's forced exposure stops at about 61-64 whatever
the value, so places that auto-exposure makes darker come out 9-14 levels too bright (Kabuki,
Badlands, 2026-11-23, `probes/exposure_range.py`); `ForcedPreExposure` hardly moves the frame.
Fixed 2026-12-02 by not forcing at all: the held real-time clock holds auto-exposure (B1).

**B4. An upscaler or overhaul that meters each view.** DLSS 5's automatic white point moved
1.10x-2.00x across 8 views of one instant: held per take (`lock_white_point`, all three games).

**B5. Wrong colours.** Red and blue swapped in saved frames (ReShade hands over the swap chain's
BGRA): `verify`'s colour check against a screen grab (fixed 2026-11-20).

**B6. Grading twice.** An overhaul with its own tonemapping plus a ReShade grade: never stack
them; judge with `preset_ab.py`/`compare_sheets.py`.

### C. Effects that differ per camera

Lens flares, chromatic aberration and edge fringing, vignette, depth of field, motion blur, film
grain, screen-space reflections, ambient occlusion and GI, local tone mapping. A real rig's
cameras would agree on any point they all see.
Check: `vignette_check.py --game` (the same patch at the centre and near each corner);
`compare_sheets.py` (two cameras of one instant side by side); `sweep_flicker.py` map; look at the
corners and around bright lights.
Games: Cyberpunk turns grain, chromatic aberration, depth of field, lens flares, motion blur and
vignette off (read back when a session opens); `vignette_check.py`: 0.93-1.08 (Kabuki, 2026-11-24).
GTA V: NaturalVision Enhanced's lens effects, fringing and screen-space occlusion off. RDR2: the
same patch of road comes out 0.57/0.20 of its centre brightness near the top/bottom corners in haze,
0.29/0.56 in sun, with Reality Redemption 2 off and with no ReShade effect at all: something in
the game's renderer makes a point darker toward the frame's edges depending on its surroundings,
like a local tone mapper (the exposure itself holds); not its HDR setting (open: ambient occlusion,
volumetric and screen-space shadow settings one at a time). Its motion blur is also on (open). Its ReShade
preset ran ChromaticAberration.fx and FakeHDR.fx until 2026-12-03, when they were taken out: over 30
time steps at Saint Denis (`hold_step_check.py`) the roughness between steps fell from 1.45/0.90 to
0.45/0.39 and the drift from 0.947/0.949 to 0.976/0.980; the corners stayed as they were (QC
rdr2-002/009). Reality Redemption 2 is screen-space ray tracing (GI, AO, reflections, shadows) and
accounts for about half of the remaining drift (neutral: 0.977/0.981 with fake HDR still on).

### D. Temporal rendering and noise

**D1. History not settled after a camera cut.** TAA, DLSS/DLAA, ray reconstruction and path
tracing carry history; a shot taken too soon after a cut is still changing.
Check: the game's settle probe (difference to the settled picture every N frames); in
`hold_step_check.py`, `within_step_diff` (two captures a few frames apart after the same cut);
`sweep_flicker.py` brightness jitter with two settle values.
Games: RDR2 40 ticks, GTA V 40 frames, Cyberpunk path traced 120 frames. GTA V Enhanced's Vinewood
sweep at 80 frames: brightness jitter 0.43 to 0.054 (open: make it the default).
A short settle also makes a shot depend on what was shot before it, so a clip's frame 1 (after the
pre-roll) differs from the rest: `first_step_ratio` over 2 on a fixed camera (`temporal_flicker.py`;
compare frame 1 against frame 3 beside frames 2 against 3).
Cyberpunk (QC fixer, cyberpunk-049, 2026-12-04, `adapters/cyberpunk/probes/first_step_probe.py`,
Cherry Blossom Market): after a far camera move or a time step the path-traced light near the
camera settles over about 600 frames, not 120: 2.1-2.7 levels of 255 off at 120 frames, 0.66 at 300,
the noise floor of 0.5 from 600. ReSTIR GI (`Editor/ReSTIRGI Enable`) is most of it (off: 1.41 at
150, 0.75 at 300); SHARC and RTXDI's history are not. Takes now run with ReSTIR GI off and wait 420
frames after a far camera jump (adapter settings `restir_gi`, `settle_far`, `far_m`, `far_deg`). A
replay of round 8's Cherry clip: camera 16's first_step_ratio 2.19 -> 1.09, but camera 00 (2.05 ->
2.29) and the Badlands clip did not gain (open; round 9 will show it over every take).

**D2. Renderer noise.** Path tracing and ray reconstruction differ from frame to frame.
Check: held spread map (uniform faint), `sweep_flicker.py`, `within_step_diff`.
Games: Cyberpunk averages frames per shot: 4 (sweep roughness 4.80 to 4.38 with the other fixes,
2026-11-22), 8 since 2026-11-24 (Badlands between clip frames: roughness 0.54/0.44 to 0.46/0.30,
brightness jitter 0.05 to 0.02). The Witcher 3 with ray reconstruction: 16% of pixels with a
spread over 4 across 16 frames, 6.4% with the game's own denoiser (PC session, 2026-11-23). GTA V:
faint noise in ray-traced reflections on marble at Vinewood (D1).
Sweep roughness, view or renderer: capture a stretch of the sweep twice at one held instant
(The Witcher 3: `adapters/witcher3/probes/sweep_repeat_probe.py`). What repeats between the passes is
the view (parallax, view-dependent reflections); |A-B| per pose is the renderer, and a pose with a
smear or unsettled history stands out in it. The Witcher 3, 2026-12-04: roughness 11.8-14.7 identical
to 0.002 in both passes, |A-B| 0.15-0.37 levels of 255 (Novigrad Docks, Crookback Bog, Mulbrydale;
QC witcher3-018, 025-028 not faults).

**D3. History or shadows that change after a time step.** A shadow or occluded area goes dark or
light for one clip frame, or switches once.
Check: `temporal_flicker.py` pops and map, then `clip_strip.py --crop` on the pop's box.
Games: RDR2 Saint Denis: a house's gable sunlit in some clip frames and in shade in others; with
the clock at 30x at frames 3, 11 and 13, at real time once (clip frame 3) in 2 of 4 takes, with 3
pre-roll steps before clip frame 1 (`preroll_steps`, capture/runner.py) in 0 of 2 (2026-11-24).
GTA V Vinewood: palm fronds' shadows on a wall differ for one clip frame and come back (wind, A6;
open).

**D4. History carried between cameras.** An upscaler's edit cache or frame generation reuses
another view's frame: OptiScaler's edit cache off, frame generation off (all games).
In a clip the order of a clip frame's shots matters in a path-traced game: `capture/shots.py` sorts
playing cameras by their angle round the rig centre, so a moving camera that crosses the +-180 degree
wrap changes the order for a run of clip frames (Cyberpunk's ST-DM rigs: clip frames 12-19).
Cyberpunk's picture keeps what the camera rendered before a cut for over 420 frames (`order_probe`:
1.135 levels after different predecessors against 0.45 between repeats), so the order showed as
brightness steps at 12 and 20 (cyberpunk-014, -049). Check: a camera's brightness steps at the clip
frames where the capture log's shot order changes. Cyberpunk's fix (QC round 9, 2026-12-05): every
clip shot gets the same history (`step_settle` 600 frames at the step view, `neutral_frames` 30
looking up from the shot's position, `settle_far` 420 at the shot); in a Cherry Blossom replay the
steps at 12 and 20 were gone and camera 00's first-step ratio fell from 2.49 to 1.03.
That settle did not remove the trace in every take: in QC round 13 Cherry's camera 00 still had blue
39.9 over the whole frame when shot right after camera 16 (clip frames 1 and 12-19) and 41.6 when shot
after the moving camera (a box at its lower left stepped -1.51/+1.55/-1.53 into 2, 12 and 20;
cyberpunk-088), and Badlands' camera 00 a first-step ratio of 2.22 (cyberpunk-046). Since 2026-12-06
Cyberpunk shoots every clip frame's shots in one order for the whole take, fixed cameras by angle and
then moving ones (adapter setting `shot_order` fixed_first, applied in `prepare_take`), so each fixed
camera has the same shot before it in every clip frame: in 30-clip-frame replays the box's largest step
fell to 0.13, Cherry's first-step ratio 2.46 -> 0.99 and Badlands' 2.22 -> 1.11 (`region_series.py`,
`temporal_flicker.py`). The take loop's order is unchanged for the other games.

**D5. Aliasing.** Edges and far detail crawl. Check what anti-aliasing the game really runs on the
machine: on Linux GTA V Enhanced runs DLSS (DLAA, nvngx_dlss loaded, sharpening 0.8) and its far
background still aliases slightly at Legion Square (open: sharpening 0, or 3840x2160 scaled
down); RDR2 runs DLSS Quality (no DLAA without OptiScaler's ratio override).

### E. Scene consistency: people, objects, detail

**E1. The population system spawning and despawning in a held world.** People appear and vanish
within one instant.
Check: a census over thousands of held frames (`hold_step_check.py`'s census with a long held
phase, or the game's entities command).
Games: GTA V: 7 gone and 9 new within 60 m over 3,000 frozen frames; nothing with the population
multipliers at 0 (2026-11-21).

**E2. People and vehicles vanishing or popping in between clip frames.**
Check: `hold_step_check.py` census (by position; ids are not stable in every game);
`temporal_flicker.py` pops (`--size 960x540` for small far people).
Games: GTA V, 2026-11-23: with the multipliers at 0 the game still removed 5 people and 2 cars
within 150 m over 30 steps at Vinewood (50-130 m out). The session now makes everyone within
`keep_radius` (150 m) its own for the take (command `keep`) and gives them back at the end: 0
people gone, 1 car at the 150 m edge; the Vinewood retake has no person popping.
RDR2, 2026-12-05: nothing held the population while a take stepped. The Saint Denis street wagons take
lost a woman about 40 m out at clip frame 65 in four cameras (beyond the 40 m obstacle list, which was
whole in that session), and the takes with a whole list had 0-3 people appearing or vanishing 30-38 m out
in 120 clip frames. `adapters/rdr2/probes/keep_probe.py` (120 steps of 1/30 s after 45 pre-roll, two
listings per step joined by position): with nothing, 6 gone and 11 new within 57 m at street wagons, 3 and
2 gone within 77 m at the plaza corner and Valentine's main street; the density multipliers at 0 every
frame alone, 0, 0 and 1 (61 m); with the session's `keep` as well (everyone within 150 m made its own,
the walkers sent off again: made its own, a walker stops, the people moving 40% -> 28%), 0 at all three
with the people moving as before (34% -> 34%, 32% -> 36%, 31% -> 29%). The adapter holds it so for every
take (setting `population`, default keep; recorded in the take).
Not every `npc_tracks.py` pop is in the pictures: in RDR2 the obstacle list itself loses people. Saint
Denis park path take (2026-12-04): 71 people listed at clip frame 19, 59 at 20, 69 at 21, 57 at 50, 50
at 52 (batches of "vanishes" and "appears" at the same spots); the man behind the fence at 11.97 m,
listed only at frames 1-19 and 52-95, stands there in near_temporal_22 at frames 19, 20, 21, 30, 51,
52, 96 and 100, and a walker unlisted from frame 50 still walks in near_temporal_19 at 49-60. So look
at the crops (`seen_by`, `--draw`) before calling an RDR2 pop real; the Valentine take's batches are
the same. The cause (open, BACKLOG): RedLua's `allpeds` at times returns a block of the pool twice
and leaves others out with the total right (the park path list held 1629 duplicates in 6901
entries, which `npc_tracks.py` drops; the gaps it reads as vanishing). In
`adapters/rdr2/probes/listing_probe.py` it showed in 2 of 5 game starts (the first listing after a
step or camera move swung 21-46 people, three calls a frame later agreed); in 3 every listing was
complete.
Cyberpunk's obstacle queries return at most 128 entities, the nearest first, and answer only from the
player: people 22-38 m out were first listed at clip frame 2 (QC round 10, cyberpunk-037: 10 at Cherry).
When the world is first held the parked player now visits eight points 25 m around the spot and what the
queries find there is kept for the take (setting `census_m`): a replay of round 10's Cherry clip listed 86
people at clip frame 1 instead of 63, 2 first listed at clip frame 2 instead of 10 (2026-12-05).
Cyberpunk's crowd system recycles its people while the world is held whenever the camera moves between
views: a crowd entity jumps 6-60 m to a spawn spot in one 1/30 s step and new ones appear there (QC round
14, cyberpunk-037/082: five different people in turn at the head of Cherry's stairs, Kabuki's far steps
emptied and refilled). `adapters/cyberpunk/probes/crowd_probe.py` holds the world as a take does and counts
appears, vanishes and jumps (over 1 m in one step) per step by entity id: at Cherry with the camera at one
view 0 new over 15 steps; with the clip frame's cameras set in turn 4 new and 13 jumps in 8 steps. Crowd
SpawnLimit 0 is refused (reads back 1). The adapter switches the crowd off while the world is held (engine
option Crowd/Enabled false, setting `hold_options`, given back when the world runs): 0 new and 3 jumps, all
in the first step (absorbed by the pre-roll); a replay of round 14's Cherry clip had `npc_tracks.py` pops
20 -> 0 (69 people listed in every clip frame), camera 00 pops 6 -> 0, and the people already there keep
walking and traffic drives (2026-12-06). A held take then gains no newcomers, as a 1-2 s clip of a real
street rarely would.
With the crowd off, it still re-places its out-of-sight people when the views change: at every 1/30 s step
of a take (the clip frame's cameras in turn) about eight crowd entities 37-61 m out swapped places with each
other, each place moving on at walking pace behind a kiosk, a pole or a wall while the entity holding it was
another one each step (QC round 18, Kabuki camera 16, `adapters/cyberpunk/probes/drawn_spots.py`). By entity
id that reads as a far person drawn at one step, gone for six and back (cyberpunk-093), and in the listing
as someone appearing behind a kiosk at clip frame 2 (102/103). The pre-roll now takes out every non-quest
crowd character that moves over 2 m in one step, up to 10 steps before clip frame 1 (settings `pool_cut_m`,
`pool_cut_tail`; steps.jsonl's first clip step records `pool_cut`): replays, listing pops Kabuki 2 -> 0,
Cherry 1 -> 0, nobody taken out at Badlands (2026-12-08). Whether a far person is still drawn late in a
take is open (cyberpunk-093) until a round shows none.
Objects hanging in the air (a bag, a held item) where nobody is drawn: in Cyberpunk a person listed by the
obstacle query can be left undrawn for many clip frames and drawn all at once later (QC round 11,
cyberpunk-078: two men at the head of Cherry's stairs, clip frames 1-25, a bag one of them carries hanging
in the air, both listed all along with their distances from the parked player smooth through 25-26).
What the game draws in a held world depends on where the parked player has been (README, Cyberpunk).
Check: pops shared by the fixed cameras at one clip frame (`temporal_flicker.py`); open the frames before.

**E3. People gliding or jumping.** Feet slide, walks do not match the ground speed, or poses jump
between clip frames: movement and animation on different clocks.
Check: watch the moving camera's video; `clip_strip.py` on a walker over 15 clip frames (about half
a stride at a normal walk).
Games: Cyberpunk at Kabuki (people gliding in sync, a leg jumping at Badlands): the real-time clock
time-lapse (A4), fixed with it.

**E4. People reacting to the hidden player.** People step around, stop, look at or greet the
spot where the invisible player stands; the rule is that the player does not exist for the scene
(AGENTS.md section 1).
Check: the path of someone walking toward the player's spot over steps, with the player hidden
three ways (`adapters/witcher3/probes/npc_watch_probe.py`: closest approach, sideways stray).
Games: RDR2 and GTA V park the player 10 m above the spot, ghosted; Cyberpunk 12 m under the
ground. The Witcher 3 drops a teleported player to the ground and with all collisions off he falls
through the world, so he stays in place as a ghost (gameplay visibility off, character collisions
off, his horse the same); parked 80 m away he took the crowd with him (59 to 7 people within 15 m).
With him hidden but solid no walker came closer than 1.05 m and two walked around him; as a ghost
one walked straight through his spot (0.13 m); 8 trials, a direction rather than a number (PC
session, 2026-11-24). Kingdom Come: Deliverance hides the player, turns off his physics and uses the
developers' invisibility command: both walkers in the trials went straight through his spot.
A reaction is a stop with the person facing the spot; `adapters/witcher3/probes/still_snap_probe.py`
counts them over steps. The Witcher 3 (Novigrad Docks, 2026-12-04, witcher3-043): none with the player
a ghost in 150 steps (14 people within 12 m), none with him shown and broadcasting in 300 steps (5
within 12 m); the finding was two walkers giving way to each other.

**E5. Level of detail switching.** Tree shapes, far geometry or a billboard pop between detail
levels from clip frame to clip frame.
Check: `temporal_flicker.py` pops and map on the far background (`--size 960x540`); the held spread
map (detail does not switch in a held world).
Games: GTA V Vinewood: the pops found were palm shadows (D3) rather than detail switching (open).
RDR2 farm yard cattle take (capture QC, 2026-12-05): a mountain knob on camera 13's horizon is a dark
low shape or a pale outcrop from clip frame to clip frame (pale in 49 of 120 in far_temporal_13, 37 in
near_temporal_13, every one of those also pale in far; `region_series.py` 77.1 or 81.3, nothing between;
`temporal_flicker.py` pops at the same box in 11 and 8 clip frames). It follows the views shot, not the
world's time: with `adapters/rdr2/probes/lod_probe.py` at the place, looking at the opposite camera and
back turned it pale within a held instant in 4 of 8 tries, pale lasted into the next step and was gone
the step after; with only 3-4 views per step it came in 0-5 of 30-40 steps against 41% of a take's clip
frames (about 130 views each), and `SET_HD_AREA` did not hold it (open, BACKLOG).
Cyberpunk Badlands (QC round 10, cyberpunk-071): the gas station across the road turned into a black
block (a far proxy) in camera 16 for one clip frame, at 8 in round 10 and at 4 and 23 in a replay, back
the next clip frame; cause not found (not the neutral look-up, not devices off). `temporal_flicker.py`'s
`glitches` find it. Shot again in the same held instant 420 frames later it is the same (Cyberpunk's probe
setting `glitch_recheck`), so it is not an unsettled frame and waiting does not repair it. A Kabuki vending
machine drawn as another model for one clip frame (7-9 blocks) is the same kind. Cause found in QC
round 13 (2026-12-06): a change of detail dissolving over the real-time clock, which the take holds (E13).

**E6. Things missing from part of a take.** Grass or props not generated, or streamed in late.
Check: watch the sweep's start against its end; `sweep_flicker.py` worst poses.
Games: The Witcher 3 at Mulbrydale had no grass in poses 0-71: a stray Enter opened the map (a
menu that pauses the world) before the teleport; the adapter now closes menus before teleports
and freezes (PC session, 2026-11-23). Kingdom Come: Deliverance at Rattay pillory (the ring and
near sweep of 2026-11-23, measured 2026-11-24): the grass patch where the player stood is short and
flat in clip frame 1 and through the whole near sweep, and stands at full height from clip frame 2
(`clip_strip.py` on ring_01; `first_step_ratio` 3.5-4.8 on the five ring cameras that see it,
1.4-2.3 on the three that do not): his body pressed it down until the ghost command took his
physics away, five frames before the hold, and grass moves on game time only. The world now runs 2 s
after he becomes a ghost before it is held (`ghost_run_s`): the retaken ring has the grass up in clip
frame 1 and first steps of 0.79-1.27. All games: people stream in for tens of seconds after a
teleport (`populate_s`). GTA V at Pillbox Hill street (the pool's take, 2026-12-07): the road's detail
texture was missing from the first shots of clip frame 1, the first pose's own view, and arrived a few
shots later in the held world (cameras 11-12 +3-10%, `camera_brightness.py`; clip frames 2 on within 0.7%).
The first pose now waits for the game's streaming requests to reach 0 (`stream_wait_frames`, 600 at most)
and every shot logs the count (`streaming` in capture_log.jsonl); a warm game at the spot had 0 at every
shot, and whether a texture's detail counts as a request is not measured yet. Not reproduced on instance
50 in fresh games (worst -1.4% at clip frame 1, with or without the take's cameras shown in the pre-roll).

**E7. People inside cameras, or deleted when a script owns them.** The obstacle policy deletes
people and vehicles in cameras at the start of a take, never what a game script owns, and retakes
when a camera ends up inside one (`tests/test_obstacle_policy.py`). RDR2's first sweep passed
through a horse's neck (2026-11-20). Someone close in front of a lens is not inside it but fills the
picture (`npc_tracks.py`'s close_to_camera: Cyberpunk's Kabuki clip, a walker 1.0-1.5 m from two
cameras for half the clip, QC round 3): an adapter may set `obstacle_front_m` (Cyberpunk 1.5) to
delete people standing that near in front of a camera, inside its view, at the start of a take.
The obstacle list itself can be wrong while the scene is right, and then both this policy and
`npc_tracks.py` see people pop in and out who never moved: Cyberpunk's entity query returns at most
128 entities (props count) and a different 128 after a step or a pose, so 14 people seemed to appear
at clip frame 2 of every Cherry Blossom Market take and Kabuki's list held 8-10 people of about 68
(QC cyberpunk-037/042). Check: the list through a hold, a step, a pose and a shot
(`adapters/cyberpunk/probes/listing_probe.py`); its count must not change while the world is held.
Cyberpunk now adds the targeting system's character search, keeps what it listed during the hold,
and leaves out people seated in a listed vehicle (2026-12-04: Kabuki 68 and Cherry 73 people,
unchanged through steps, poses and shots; `npc_tracks` pops at Cherry 15 to 4-6).

**E8. The player in the picture, or affecting the scene.** Visible, its collision or AI still
active. Parked out of sight with streaming kept at the spot; check the "subject visible" health
problem. Parking side effects: under water at Northside docks Cyberpunk's camera parent drifted
8.7 mm, which a recovery now corrects (pose check, F3).

**E9. People at rest frozen while walkers walk.** People standing or sitting do not move a bone
through the clip (no weight shift, head turn or gesture) in some cameras, while walkers walk on: an
engine that animates only the people the rendered camera sees, with the camera held one way through
the time steps, freezes everyone behind it in the other cameras' pictures.
Check: a take's still people per camera (`tools/take_pose_change.py`: how much
each still person's box changes over the clip against the picture's floor, with crops to look at),
or in the game their bones through steps with the
camera facing away (`adapters/witcher3/probes/bone_probe.py`, `replay_probe.py --bones`).
Games: The Witcher 3, QC round 7 (witcher3-040: 22 of 37 tracked people with a path of 0.0 m at
Novigrad Docks; in free play, the camera facing one way for 12 s, 12 of 14 people behind it did not
move a bone). The camera now turns through 3 directions round the step pose during every step
(adapter setting `step_spin` [3, 90]): frozen still people over 20 clip frames 19 of 24 to 2 of 21,
the pictures otherwise unchanged (2026-12-04). RDR2, GTA V, Cyberpunk, KCD and Death Stranding not
checked (BACKLOG).

**E10. Ambient animals spawned by the camera's view.** Birds or other ambient life appear or vanish
between clip frames where nobody could have brought them: a system that spawns them only out of the
rendered camera's view, set off when the camera turns during time steps.
Check: `clip_strip.py --diff` on a crop of the spot (`temporal_flicker.py`'s pops at 480x270 missed
three pigeons); in the game, the ambient system's counts through steps (The Witcher 3:
`adapters/witcher3/probes/replay_probe.py --lairs`).
Games: The Witcher 3, QC round 8 (witcher3-041): the game's bird managers (CBirdsManager,
birdsManager.ws) spawn pigeons, crows and seagulls only while out of the rendered camera's view, on
game-time timers; the camera's turn during every step (`step_spin`, E9) set them off, three or four
pigeons on the Novigrad Docks quay between clip frames 10 and 11. Our freeze now holds the bird
managers to the end of a take: no bird spawned, despawned or destroyed for being out of view (replays:
birds spawned at clip frames 2 and 15 before, counts unchanged over 15 and 30 clip frames after;
2026-12-04). Other games: look for ambient-life systems that test visibility against the rendered
camera.

**E11. People passing through each other.** A walker brushes through another person or a file of
people: bodies interpenetrate for a few clip frames.
Check: `npc_tracks.py`'s `contacts` (body boxes intersecting: frames, closest centres, depth) and
`overlaps` (centres under 0.5 m, flagged); tie the picture to its tracks.
Games: The Witcher 3, the game's own steering lets walkers brush through others (witcher3-039/042/047,
accepted by Nathan 2026-12-04, not a capture fault); QC round 10 at Novigrad Docks: a walker through a
guards' file, contacts up to 0.25 m deep at centres 0.64 m. Not caused by the take's stepping (1 ms
of game time a frame): at Novigrad Docks walkers passed within 0.5 m of each other 1.84 times per
walker-minute with take-like frames and 1.68 with play-like frames of 28-36 ms
(`adapters/witcher3/probes/pass_probe.py`, 2026-12-05). QC round 11: two walkers head-on, centres
0.30 m apart, boxes 0.61 m deep (witcher3-049); the game's steering bends one aside, but too little
and too late. RDR2 (Theater corner crowd take,
2026-12-04): 2 contacts among 55 people over 119 clip frames.

**E12. People whose look has no real counterpart.** A crowd character dressed in something no real
person wears (plausibility).
Check: look at the people the obstacle list names nearest the rig in the frames; the game's
appearance names in the census.
Games: Cyberpunk 2077's chrome-skinned "dolls" (`service__sexworker_wa_doll_09` full body, `_05` the
head; QC round 12, cyberpunk-085, Badlands' red smoker): re-dressed to an ordinary appearance of their
own record (`doll_07`) when the world is first held (adapter setting `redress`, session command
`redress`, render metadata `redressed`, since 2026-12-06); `adapters/cyberpunk/probes/dress_probe.py`
shows a character in each appearance at one held instant.

**E13. Dissolves stalled by a held clock.** An engine that crossfades a change of level of detail or
look over real time leaves it half done in a held world, and it finishes at an unpredictable step:
hard noise-pattern blotches (a dissolve mask) on a surface that recover a little each step, a far
object drawn as a black proxy for one clip frame, a bush changing its look once per take at a random
step.
Check: `region_series.py` on the region (a large step, then a slow recovery) and `temporal_flicker.py`
glitches and pops.
Games: Cyberpunk 2077 dissolves such changes over `Rendering/DissolveTime` (0.5 s) of the real-time
clock, which a take holds at 1/5,000 (A3). Sessions set it to its floor since 2026-12-06 (adapter
setting `dissolve_time` 0.001, read back 0.001; QC round 13). In 30-clip-frame replays of round 13's
clips: Badlands' bush (cyberpunk-003, once per take since round 3) largest step +11.0 -> 0.39 and the
fixed cameras' pops 11 -> 0; the gas station's black block (cyberpunk-071, 1-3 a take) none; Kabuki's
board over the scaffolding, a cow-pattern blotch (cyberpunk-087, also round 10's cyberpunk-057),
largest step -24.4 -> 0.38.

**E14. A character effect with no real counterpart.** A smoker's exhale drawn as a saturated coloured
cloud that hangs about 2.5 s and lays a tint over what is behind it (plausibility, lighting accuracy).
Check: the share of strongly coloured pixels per shot near the person (Cyberpunk:
`adapters/cyberpunk/probes/magenta_probe.py <take>`).
Games: Cyberpunk 2077's cigarette exhale (`cigarette_smoke_exhaust` and its `_pink`/`_small` variants on
every character's effect spawner, `fx_communities`) is magenta (Johnny's cyan); QC round 14-16,
cyberpunk-084/092, Badlands' smoker. The adapter takes those effects off every character when the world
is held (setting `fx_cut`, since 2026-12-07): in the Badlands sweep magenta pixels 0.41% of the picture on
average and 22 of 82 poses over 0.5% before, 0.005% and none after (47 characters, 553 effects); she still
smokes, without the cloud. No exhale variant of a real colour was found (magenta and cyan tried).

**E15. Sparks or debris held in the air at one spot.** A shower of particles hanging round one object for
a whole held instant (plausibility). Look first for a device the capture switched off there.
Check: the share of bright specks round the spot over the sweep's poses (Cyberpunk:
`adapters/cyberpunk/probes/sparks_probe.py <takes> --around x,y,z0,z1,r`).
Games: Cyberpunk 2077's traffic and crossing lights burst into sparks when switched off, which the
session's `devices_off` did (QC round 16, cyberpunk-100 and the older 040/079: Kabuki's utility pole). The
adapter leaves those classes on (setting `devices_keep`, since 2026-12-07): Kabuki sweep, 32 poses, specks
round the pole 2.44% -> 1.60% (the rest is the pole's texture), devices switched off 53 -> 44. Lit, the
lights change colour over game time as real ones do; a Kabuki replay's first 10 clip frames had camera 16's
brightness jitter 0.070 -> 0.011 and no pops.

### F. Things on screen and the frame itself

**F1. The HUD and mod overlays.** Hide the HUD every frame if the game redraws it; turn mod
overlays off at install (ReShade, CET, OptiScaler toasts, trainers). Nothing detects a small
overlay. The Witcher 3's debug console slides shut over 0.2 s after a command: nothing is captured
sooner than 0.45 s after one; and when the key that closes it is lost (Linux, 2026-11-24: one shot
of a 345-pose near sweep at Crookback Bog had the console over its top quarter, a dark frame in the
sweep: `sweep_flicker.py` brightness jitter 1.52 against 0.04 elsewhere), `capture()` now finds its
green echo in the shot (`session.console_in`) and the shot is taken again after `recover()` closes
it. Kingdom Come: Deliverance takes commands through its console too: the
session checks a frame for the open console (a solid black line at half height) and recovers when
it is out of step; anything else typing into the game while a worker runs breaks this (a probe
did once and failed a near sweep).

**F2. Menus, pause and loading screens.** `capture/checks.py` flags grey pause screens by
saturation (121 of 130 in the take of 2026-11-20); the adapters close menus with Esc and report
them as health problems. The Witcher 3 shows a loading screen with black frames after a far
teleport: the adapter waits for streaming and black to end.

**F3. Pose and field of view.** The rendered camera must match the asked pose (Cyberpunk: 5 mm,
0.05 degrees) and FOV; FOV changes that ease over game time cannot arrive in a held world
(Cyberpunk renders at the widest FOV and crops). Window client size 16:9 at the capture size
(other ratios letterbox).
