"""Cyberpunk 2077 (patch 2.5, Steam), through Cyber Engine Tweaks (our loader mod, lua/capture_mod),
the ReShade capture add-on, and the session job lua/jobs/cam_session.lua.

How a take is captured (found in the running game, 2026-11-21, probes/):

Freeze: the game's own time dilation, set near zero (the engine reports 1e-6). The simulation
clock stands still (0 s over 60 frames) while frames render, scripts run, a moved camera is
followed and a teleport still takes effect. Photo mode is not used: it has its own camera and
(per the Ultra Plus notes) switches the denoiser.

Camera: the player's first-person camera component. It hangs on the player's head and takes a
position and rotation relative to it, in the head's own frame (right, forward, up). The session
measures the head's world transform with the offset zeroed (anchor) and then places the camera
at world poses relative to that. Every answer carries the pose the engine actually rendered,
which capture() checks against the pose asked for.

Player: its body cannot be hidden from scripts (SetInvisible only hides it from characters), so
while the world is held it is moved straight down under the ground (park_depth), out of every
camera; the camera offset makes up for it. Hiding the subject therefore also holds the world,
and view() holds it for the moment of a preview.

Field of view: the camera eases towards a new field of view in world time (about a second), so
in a held world a new value never arrives (SetFOV, the fov property, zoom, re-activating the
component and a time dilation of the player's own were all tried; a memory write of the eased
value did not take either: fov.py). A rig has cameras of more than one field of view at the same
instant, so the camera stays at one field of view for a whole take: the widest any of its
cameras has (prepare_take sets it before the world is held). A camera of that field of view is
the rendered frame as it is; a narrower one is cut out of the middle and resampled to the
output size. With the render size at the output size (2560x1440, the default) that enlarges
the narrower cameras: in a rig of 54.7 and 75.9 degree cameras the 54.7 degree ones are made
from 66% of the frame. Rendering at 3840x2160 (adapter setting render_size, and
`capture install cyberpunk --resolution 3840x2160`) keeps them one to one.

Exposure: auto-exposure adapts to every view, so along a sweep the brightness of the whole frame
went up and down (Nathan, first near sweep). The engine option Rendering/ForcedExposureAvgLum
fixes it: two poses that auto-exposure both brought to about 48 of 255 read 39.9 and 24.7 at
one forced value. Until 2026-12-02 a take was locked to the value that reproduces its first shot's
brightness, found by bisection (_lock_exposure, lock_exposure True). That lock has a floor: past a
forced value of about 10 the frame hardly darkens, so in bright places it could not reach what
auto-exposure gave (QC round 5: Badlands locked at 173 for auto's 160, Kabuki 78.6 for 69.3, both at
the top of the search; cyberpunk-004/007/019), and a first shot brighter than the rest of the rig
left the rest dark (Cherry: 47.9 at the first shot, 18-25 over half the sweep; cyberpunk-010).
The held real-time clock holds auto-exposure itself: with no forced value, after 300 frames on views
from 55 to 196 of 255 the target view read 115.7 and 116.0 against 115.25 (tools/exposure_check.py,
Badlands, 2026-12-02; differences of 1.4-2.1 are path-tracing noise). So a take now meters
(lock_exposure "meter", _meter_exposure): the brightness of up to meter_views of its views at one
forced value, the view of the median brightness chosen, auto-exposure let settle there, then the
clock held: every view of the take gets the exposure auto-exposure gives the rig's middle view.
Auto-exposure comes back when the subject is shown.

Settle: path tracing gathers light over many frames. After a cut, captures 40 frames apart
differed by 3.7 levels of 255 (frames 5 to 40), 1.9 (40 to 80), 1.5 (80 to 120), 1.2 (120 to 160)
and then stayed at 1.0 to 1.3 up to 640 frames: what is left is noise that does not settle, and
screens and holograms that keep playing in real time (probes/converge_probe.py, Cherry Blossom
Market at noon, 3840x2160, 13 frames/s). Hence 120 frames per shot, where RDR2 and GTA V take 40.
Auto-exposure is not the cause: with the engine's eye adaptation off the drift was the same.
That was a cut between nearby views. After a far cut, or a time step, the light near the camera takes far
longer (QC round 8, cyberpunk-049/014; probes/first_step_probe.py, Cherry Blossom Market, 2026-12-04): camera
16 shot 120 frames after a step taken at the metered view was 2.1-2.7 levels of 255 off the picture it settles
to (4.4 on the floor near the rig), 0.66 after 300 frames, at the noise floor (0.47-0.52) from about 600.
Most of it is ReSTIR GI, the path tracer's reservoir reuse of indirect light (Editor/ReSTIRGI Enable): off,
1.41 at 150 frames, 0.75 at 300, 0.56 at 600. Its switch changes the settled picture by 2.3 levels (mostly
the billboard's red reflection on the wet floor) and not its fine noise (high-pass std 10.11 on, 10.24 off).
SHARC (Enable false, DownscaleFactor 1), RTXDI's MaxHistoryLength 2 and ReSTIR GI's MaxReservoirAge 4 (1.65)
did not remove it. With a 120-frame settle a clip's picture depended on what came before each shot: clip
frame 1 (after the pre-roll, at the first camera's own view) was the odd one in every camera of every take
(first_step_ratio 2-2.5), and Cherry's moving camera stepped by 1 level into clip frames 12 and 20, where its
pose comes within 0.5 m and 15 degrees of the metered view the steps are taken at (heading -89.75 degrees),
so it was shot without a far jump in between. So ReSTIR GI is off in sessions (setting restir_gi), and a shot
after a far camera jump (far_m 0.5, far_deg 15) waits settle_far frames (420); a sweep's neighbouring poses keep
settle. A replay of round 8's Cherry clip with it (probes/replay_take.py): camera 16 first_step_ratio 2.19 ->
1.09, roughness 0.735 -> 0.632, brightness jitter 0.17 -> 0.12; camera 00 roughness 0.78 -> 0.65, its ratio
2.05 -> 2.29 (it sits within 0.5 m of the moving camera, so from clip frame 2 on it is shot 120 frames after
it, at clip frame 1 420 frames after camera 16). Every clip shot at 420 frames (a step counted as a jump too)
was worse in a second replay: camera 16 stepped +2.08 into clip frame 12 and -2.04 into 20, jitter 0.34,
camera 00 jitter 0.19 and 12 pops; not kept. Cherry's change at clip frames 12-19 (cyberpunk-014) is a real
change of the light on the lower right of camera 16 (+5 to +13 levels there in that replay, a dip of 3-5% in
round 8): its sign and size follow the settle, it comes exactly where the moving camera's heading crosses due
east (-90.09 -> -89.91 degrees at 11 -> 12, -90.00 -> -90.15 at 19 -> 20), and in one held instant the moving
camera's poses 11 and 12 read alike (47.11/47.10). Found in QC round 9 (2026-12-05): it is the shot order. The
take loop sorts a clip frame's shots by their angle round the rig centre (capture/shots.py), and the moving
camera's position crosses the +-180 degree wrap at clip frames 12 and 20, so from 12 to 19 it is shot first, right
after the step (at the metered view, a near pose: 120 frames), and camera 16 second, where otherwise the order is
16, moving, 00 (round 9's capture log). What the camera rendered before a cut stays in the picture long after
it: in one held instant (probes/order_probe.py, Cherry, every shot 420 frames) the moving camera's pose 12 after
camera 16 and after its neighbouring pose 13 differed by 1.135 levels of 255 (mean absolute), against 0.453 between
repeats after the same one; SHARC off left it (1.115 against 0.541). Edges and a soft haze on the floor, as a
reconstruction history that is not reset at a cut would leave. Looking straight up from the shot's own position for
30 frames before the shot (neutral_frames) took it to 0.622 against 0.540. A replay of round 9's Cherry clip, clip
frames 1-21 (probes/replay_take.py): the moving camera's steps into 12 and 20 -1.44/+1.37 -> -0.95/+0.86 with
step_settle and every clip shot at settle_far, -> none flagged (under 0.3) with neutral_frames as well; its
brightness jitter 0.112 -> 0.070; camera 00's first_step_ratio 2.49 -> 1.03 (cyberpunk-049), roughness 0.68 -> 0.56;
camera 16 ratio 0.90 -> 1.16, jitter 0.035 -> 0.074 (no step flagged). A clip frame takes about 80 s instead of 48. So every clip shot (not a sweep's) now
has the same history whatever the order: after a time step, step_settle (600) frames at the view the step was taken
at (the light's settling after a step, above), then for each shot neutral_frames looking up from its position and
settle_far (420) at its pose. A sweep's neighbouring poses keep settle.

Real-time clock: video ads, holograms and blinking lights run on the clock the game's own code
reads (the real time), not on the simulation's, so a held world does not hold them: one pose
captured ten times showed them changing (Cherry Blossom Market, 2026-11-22). Our clock plug-in
(addons/clock, capture_clock.asi, installed by `capture install cyberpunk`) slows that clock in
the game's exe and in Bink, its video player, while a take is captured (hold_clock). Stopped
outright the game quits at once (clean shutdown, twice); at 1/10,000 it runs on, and pixels
varying by more than 12 of 255 across ten captures went from 0.13% to 0.008% (frame rate
unchanged; probes/clock_probe.py). The default 1/5,000 leaves a margin: the game seems to need
the clock to move about a microsecond per frame (at 1/100,000 it quit), and a 17-minute take
then plays about 0.2 s of an ad. Bink held alone changed nothing: the screens follow the exe's
clock. A near sweep at the market with it: the billboard shows one frame across all 345 poses
(it played before) and the brightness jitter along the sweep fell from 0.59 to 0.045 levels of
255 (tools/sweep_flicker.py). The clock runs again when the subject is shown, and after a hold the
game's clocks run behind real time by as long as they were held.

Time steps: the game's frame time follows that clock (the world running with the clock at 0.1:
0.355 s of simulation while the clock moved 0.397 s and real time 3.5 s; Kabuki Market,
2026-11-23, probes/step_clock_probe.py). Until 2026-11-23 a step slowed only the simulation (time
dilation up to 0.1) and released the clock for the step, so what runs on it moved 1.67 s per 1/30 s
step (the same probe): ads changed picture every clip frame, foliage and people's small motions
ran 50 times too fast (Kabuki and Badlands takes, BACKLOG). A step now keeps the dilation at 1 and
slows the clock alone (session command step), so both move by the step; the clock never goes below
clock_scale, and the last microseconds are taken by the dilation. A step lands within its tolerance (2 us) unless a
slow frame comes at its end: Cherry's step into clip frame 5 in QC round 9 took 33.54 ms (18 frames; the others
33.331-33.336, cyberpunk-062). What a step runs over or under is taken off the next one (advance, _time_ahead), so
clip frame n stays at n/fps of world time as The Witcher 3's does. Held, the clock still runs at clock_scale (1/5,000),
and a clip frame of three cameras holds the world about 76 s, so what runs on the clock moved about 15 ms more per clip
frame than the world (QC round 10, cyberpunk-064: a Cherry ad typing its slogan at 1.46 times its speed). A step now
moves the clock by 1/fps less that creep, the world by the whole step, at a time dilation over 1 (clock_carry;
probes/clock_carry_probe.py, 2026-12-05: clock per step over world 1.148 -> 0.935, the world's steps unchanged).
A replay of round 10's Kabuki clip with it (and census_m, below), all 30 clip frames: the large board over the
scaffolding stayed plain throughout (camera 00, crop 0.57,0.0,0.07,0.18, tools/region_series.py: 104.16-104.48,
largest step 0.32; round 10: 105.1 at clip frame 12, black blotches from 13, 75.9, recovering by about 2.5 a frame,
cyberpunk-057), and camera 00 roughness 0.641 -> 0.327, brightness jitter 0.071 -> 0.025, pops 3 -> 0 (camera 16
0.542 -> 0.440, 0.025 -> 0.019). The once-per-take switches came only with the held clock (Mid-clip changes); with
the clock now at the world's pace one was not seen in that take.

People and vehicles near the rig (obstacles): the game's query (GetEntitiesAroundObject) returns at most
128 entities, props and devices included, and which 128 changes with a time step or a new camera pose. At
the Cherry Blossom Market 128 things are within 40 m of the player, 85 of them people; for the take's 40 m
around the rig it listed 28 people after the hold, 42 right after a step, 31 a moment after the next pose
(probes/listing_probe.py, 2026-12-04), so 14 people seemed to appear at clip frame 2 of every take there
(QC cyberpunk-037). Kabuki, whose props fill most of the 128, listed 8-10 people. The session now adds the
targeting system's search for characters (TSQ_NPC, its own limit of 128 parts, no props) and remembers what
every listing and every step's end finds while the world is held, listing it as long as it stays in the
world (cam_session.lua, obstacles): Kabuki 68 people from the first listing on, unchanged through steps,
poses and shots; Cherry 65 at the first listing, 73 after the first step, then unchanged. Those 8-10 more were
there all along: a query from the parked spot found 71 people, from eight points 25 m around it 194 entities
(Cherry, 2026-12-05). So when the world is first held the parked player is moved to those points and back and what
they find is remembered (census_m): a replay of round 10's Cherry clip listed 86 people at clip frame 1 and 88 at
2 (round 10: 63 and 73), 2 first listed at clip frame 2 instead of 10 (tools/npc_tracks.py pops).
Devices switched off are checked after every time step and switched off again if on (devices_reoff in steps.jsonl;
QC round 10, cyberpunk-071: a Kabuki vending machine was another, lit model in one clip frame only). Switching
them off is not what swaps that model: at camera 16's pose it is the same with devices on and off (2026-12-05).

Mid-clip changes, what they are not (QC round 7, 2026-12-04, probes/replay_take.py: a take's own shots
again): Badlands' bush and grass shadows changing once per clip (cyberpunk-003/046: clip frames 26, 28, 19
in rounds 3, 6, 7) and Cherry's floor light dipping at clip frames 12-19 (cyberpunk-014: the same clip
frames in rounds 6 and 7 and two replays, every camera, 0.5-1.2 levels of 255, local, not the exposure).
Not things waiting on the real-time clock: 30 s of it running, world held, after the pre-roll's views left
both (Badlands at clip frame 26, Cherry at 12-20) and made Cherry's camera 16 flicker more (brightness
jitter 0.27, 0.08 before). Not the devices switched off fading: 300 running frames after switching them off
instead of 30, Cherry's dip at 12-20 again. Not where another camera pointed: Cherry's camera 16 after the
moving camera's pose 11 or 12 (whose forward vector crosses due east where the dip starts) differs by 0.68
levels against 0.65 after the same one (probes/order_probe.py), and the moving camera's own poses 11 and 12
read alike in one held instant (52.4-52.6). Not the parked player (at z 0 in every shot).
The first clip step still changes more than the later ones (Cherry's camera 00: 1.78 levels of 255 from
clip frame 1 to 2, 1.0-1.1 after; the shading of a whole shutter and a vending machine, a walker on the
stairs 1-2 m on), as round 7's takes had it (first_step_ratio 2.0-2.6). Taking the pre-roll's last 10 steps
at the metered view, as every step after a shot is, did not change it (camera 00 2.01, camera 16 2.83).

What is drawn in a held world (QC round 11, 2026-12-05, probes/proxy_probe.py at the Cherry Blossom Market, camera 00's
first pose). The once-per-take switches of round 11 were all a change of what is drawn, not of light: Badlands' bush
turning paler and finer at clip frame 15 with the smoker beside it lit the same (cyberpunk-003), Kabuki's board at 10
(cyberpunk-057), and at Cherry two men at the head of the stairs not drawn in clip frames 1-25, the bag one of them
carries hanging in the air, drawn from 26 (cyberpunk-078; both listed all along, their distances from the parked
player smooth through 25-26, 37.39->37.34 and 42.17->42.22 m, so no distance threshold). What the game draws depends on
where the parked player has been: a census in one held instant changed 585 blocks of 16 px (over 20 levels) of camera
00's picture (a woman on the stairs drawn, steam on, an ad screen and the structure behind it gone), and with the
player standing at the rig, world held, the picture is the post-census one; parked again, 23 blocks from it. Running
the real-time clock 90-300 frames with the world held, the camera at the shot or turned 180 degrees, changed 2-24
blocks (screens, steam). A character's mesh components are not the switch: full meshes are on for everyone within
about 33-35 m of the parked player and the proxy beyond (people the census passed near keep full meshes out to 46 m),
but switching 23 people's full meshes on changed nothing drawn (0 blocks).

What the view the world runs at does (QC round 12, 2026-12-06, replays of round 12's Badlands and Kabuki clips,
probes/replay_take.py). Every time step and its step_settle are taken at the metered view, and the things that went
wrong in round 12 were mostly behind it: Badlands' gas station (cyberpunk-071, horizontal dot with the metered view's
forward -0.92) and Kabuki's group of four not drawn at 27-28 (cyberpunk-081, -0.98). Tried, each one replay of 30 clip
frames (bush switch: camera 16 crop 0.175,0.4,0.138,0.156; station: temporal_flicker glitches in 0.15,0.156,0.212,0.111):
streaming culling off (engine_options Streaming/Culling/Fallback Enabled and Streaming/Culling VisibilityQuery false):
bush at 27, station at 24, camera 00's vegetation worse (-0.47 into 28). The pre-roll's last 90 of 150 steps at the
metered view (preroll_meter_steps 90): camera 00's first step ordinary (first_step_ratio 2.37 -> 1.06), bush at 10/11,
station at 9, 14, 19. Steps and step_settle at camera 16's view (step_view / step_camera near_temporal_16): at Badlands
the bush already in its later state at clip frame 1 and the station only at 2, brightness jitter 0.05-0.07 -> 0.02-0.03;
at Kabuki camera 00, then behind the step view, had the board over the scaffolding blotched black from 17 (cyberpunk-057)
and people on its far steps drawn and undrawn. The camera turning 12 degrees a frame during the steps (step_spin_deg 12,
settle at the metered view): bush at 29, station at 4, 12, 26; turning through step_settle as well: bush at 17, station at
2 and 24. So the station's drop-out follows which way the held view looks only loosely, the bush's switch (which can
also come before clip frame 1) not at all; those settings stay off and are kept for probing.

People with no real counterpart (QC round 12, cyberpunk-084/085, 2026-12-06, probes/npc_look_probe.py and
probes/dress_probe.py at Badlands). The smoker 1.45 m from the rig centre is a crowd character
(Character.SexworkerFemale, not a quest one) whose appearance is picked at random each time she spawns:
service__sexworker_wa_doll_03, _05, _07, _08 in four visits. Each of doll_01..doll_09 put on her in one held instant
at camera 16's first pose: doll_09 is the one round 12 had, a full-body glossy red chrome skin, face and hands
included (what the reviewer read as a flat red-orange mislit body: it is the material), doll_05 has a chrome
head; the others are ordinary skin and clothes. So when the world is first held (hide_subject, after the census)
every non-quest character within redress_m of the spot whose appearance name contains a key of `redress` gets
that key's appearance (session command redress; '-' takes the character out instead): doll_09 and doll_05 become
doll_07, same person, same pose, same smoking. A test with her dressed as doll_09 beforehand: redressed
doll_09>doll_07 and camera 16's picture shows ordinary skin (render metadata `redressed`). Her magenta smoke puff
comes with every appearance (and goes when she is removed), so it is her effect, not the appearance and not the
lit display by door 106 (screen dark under devices_off).
The puff (QC round 16, cyberpunk-084/092, 2026-12-07, probes/held_driver.py at Badlands, camera 16's first pose,
world held): every character's fx_communities effect spawner holds the exhale effects cigarette_smoke_exhaust,
_pink, _small, _small_pink (two resources: _pink and the plain one are one resource, hash 12618111174058681641), _green,
_yellow and Johnny's. Each started on her by script and run 15 steps of 1/30 s: the plain and _pink ones are the
saturated magenta cloud, _johnny a cyan one; it hangs about 2.5 s and lays a pink haze over her and the bushes.
Her cigarette (Items.crowd_cigarette_i_stick in her right hand) has its own wisp (the item's vfx_cigar 'smoke'),
grey-white. So when the world is first held (hide_subject, after redress) the session's fx_cut takes every effect
named in `fx_cut` (default 'smoke_exhaust' and 'inhale_drug_exhale') off the effect spawners of every non-quest
character within redress_m, and kills any of them playing (entKillEffectEvent). Measured: with the entries taken off,
the _pink effect started on her draws nothing; a puff 10 steps old is gone 3 steps after the kill. She still smokes
(the cigarette, its ember and wisp stay). The crowd system is off while the world is held (Crowd), so nobody arrives
later with the effect.

Shot order (QC round 13, cyberpunk-088, 2026-12-06). neutral_frames and settle_far did not take away all of what the
shot before leaves in a picture. Round 13's Cherry clip, camera 00 (whole frame, tools/region_series.py): two states,
blue 39.9-40.0 / red 53.9 when shot right after camera 16 (which faces the other way; clip frames 1 and 12-19) and blue
41.5-41.7 / red 53.4 when shot after the moving camera (2-11, 20-30); the dark orange box at its lower left stepped
-1.51, +1.55, -1.53 levels into 2, 12 and 20 and under 0.13 elsewhere. The moving camera likewise (blue 39.9 after
camera 16, 41.4 when shot first). The order changed because the take loop sorts a clip frame's shots by each shot's
own angle round the rig centre and the moving camera crosses the +-180 degree wrap (at 12 and 20 at Cherry; 3, 8, 12,
20, 24, 28 at Kabuki), and clip frame 1 has no moving camera. So the adapter puts every clip frame's shots in one
order (shot_order "fixed_first", prepare_take): fixed cameras first, by angle, then the moving ones; every fixed
camera has the same shot before it in every clip frame, clip frame 1 included. A replay of round 13's Cherry clip,
clip frames 1-21 (probes/replay_take.py): the box's largest step 1.55 -> 0.13; camera 00 brightness jitter 0.099 ->
0.050, first_step_ratio 2.46 -> 1.13, exposure_drift 1.011 -> 1.001, roughness 0.71 -> 0.58 (tools/temporal_flicker.py);
the moving camera's jitter 0.094 -> 0.053; camera 16 unchanged (0.075 -> 0.074).

Dissolves (QC round 13, cyberpunk-003/046/071/087, 2026-12-06). When an object changes its level of detail or its look,
the engine dissolves the old one into the new over Rendering/DissolveTime (0.5 s), and the dissolve runs on the
real-time clock, which a take holds at 1/5,000 and moves by about 1/fps a step. So a change that starts in a held
world stays half done for many clip frames: Kabuki's board over the scaffolding blotched in a hard black and white
noise pattern (a dissolve mask) from one clip frame and coming back by 1.5-2.5 levels a clip frame (cyberpunk-057/087),
Badlands' bush switching once per take, its gas station a black block for one clip frame. That is also why the
switches came only with the held clock (Mid-clip changes, preroll_steps) and at no fixed step, view or wall time. The
session sets the option to its floor (dissolve_time 0.001; the game reads back 0.001 for anything smaller), so a
change is done within a frame of any clock. Replays of round 13's clips with it and shot_order (probes/replay_take.py,
30 clip frames each; tools/temporal_flicker.py, tools/region_series.py):
- Badlands: bush crop (camera 16, 0.175,0.4,0.138,0.156) +11.0 into 24 -> largest step 0.39; the gas station's
  drop-out (camera 16 glitch, 39 blocks at 16) -> none; pops in the fixed cameras 11 -> 0, glitches 1 -> 0; brightness
  jitter camera 00 0.061 -> 0.010, camera 16 0.025 -> 0.009; camera 00 first_step_ratio 2.22 -> 1.11 (cyberpunk-046).
- Kabuki: the board (camera 00, 0.54,0.0,0.1,0.15) -24.4 into 28 -> largest step 0.38; camera 00 pops 5 -> 0, its
  brightness jitter 0.073 -> 0.028, camera 16 0.074 -> 0.039, the moving camera 0.093 -> 0.034.
- Cherry Blossom Market: pops in the fixed cameras 2 -> 0; brightness jitter camera 00 0.099 -> 0.037, camera 16
  0.075 -> 0.037; first_step_ratio 2.46/1.84 -> 0.99/0.97; tools/npc_tracks.py pops 1 -> 0 (86 people, all listed
  from clip frame 1).
Not changed by it: people 41-42 m from camera 00 on Kabuki's far steps still drawn in some clip frames and not in
others (cyberpunk-082; two gone 1 -> 2, one 5 -> 6, four others there from 7).

Crowd (QC round 14, cyberpunk-037/082, 2026-12-06, probes/crowd_probe.py at the Cherry Blossom Market). People at the
head of Cherry's stairs (z 20.7, 33-38 m out) and on Kabuki's far steps were drawn in some clip frames and not in
others, now more than before because the dissolve no longer hides it. The crowd system recycles its people: in a held
world, with the camera set to the take's three cameras every clip frame (as the take does), the same crowd entity
jumped 6-60 m from one spot to another in one 1/30 s step, and new ones appeared at the stair top's spawn spot
(-666.7, 954.7, 20.7), which round 14's listing shows as five different people in turn. With the camera held at one view
nothing changed over 15 steps, so it is the crowd system's reaction to the views moving. Engine option Crowd SpawnLimit 0
is refused (reads back 1); Crowd Enabled false while the world is held (setting hold_options, given back when it runs
again) stops it. Per step over 8 steps (crowd_probe, step then the clip frame's cameras held 300 frames each):
4 new + 13 jumps with the game's setting, 0 new + 3 jumps (all in the first step after the hold) with the crowd off.
A replay of round 14's Cherry clip with it (probes/replay_take.py, 30 clip frames): tools/npc_tracks.py pops 20 -> 0
(69 people listed in every clip frame; round 14 80-82, changing), camera 00 pops 6 -> 0 (tools/temporal_flicker.py),
the stair top unchanged through the clip. People still walk (25 of 69 tracks over 0.5 m/s) and traffic drives: the
crowd system off stops its spawning and recycling, not the people it has. Camera 16's roughness 0.56 -> 1.19 is cars
and a walker passing close in this visit (its frame 1 against 30). Kabuki, the same: camera 00's far steps keep their walkers through
clip frames 2-30 (round 14 emptied and refilled them at 5-7 and 9), camera 00 pops 1 -> 0. Not changed by it: a walker
there drawn at clip frame 1 and not from 2 though listed at the same spot in both (40.3 m from camera 00), the 'listed
but not drawn' kind of What is drawn in a held world (cyberpunk-078/082, cause not found).
Round 15 (2026-12-07, takes with the crowd off, no replay): no listed person in a fixed camera's picture was drawn in
some clip frames and not in others. Every listed person 28-46 m from camera 00's or camera 16's lens and inside its
picture (39 in the three clips) was cropped through clip frames 1-30, its box's change measured per step: largest step
against the median 1.1-2.4 but for one (Kabuki camera 00 n:17, 9.1: a car driving out from in front of it). The raycast
from that camera hits a wall 3.2 m in front of n:17, and n:68, the one person listed late (clip frame 2), walks behind
an ad kiosk in every clip frame of camera 16. So both are out of every picture. temporal_flicker pops 0 in every
fixed camera of the three clips. (Round 15's Kabuki camera 00 did frame the far steps of cyberpunk-082 after all: its
pose looks due east at them, top centre behind the parked cars, pixels about 1150-1500 x 230-440.)
Round 16 (2026-12-07): in round 16's Kabuki clip the same three people on the far steps are drawn in all 30 clip frames
of camera 00. In a replay of its first 10 clip frames (probes/replay_take.py, the round's defaults with devices_keep) a
walker there was drawn at clip frames 1, 2, 4 and 6 and not at 3, 5, 7-10, at a different height on the steps each
time, and nobody was listed there (the only listed person near that spot stood still). In a held session at camera
00's pose (probes/held_driver.py), 13 captures over 12 steps of 1/30 s, camera 16 shot between them in 6, the one person
on the steps (a crowd tenant 39.1-39.7 m from the parked player, found by the targeting search only) was drawn in every
capture. So the 'drawn in some clip frames' kind is still there, now for an unlisted person; the top of the steps is
41-42 m from the parked player, past what the obstacle queries reach, which fits people beyond about 40 m of the player
being drawn by some other means than a listed character (not measured; cyberpunk-082 open).
Round 17 (2026-12-07, cyberpunk-093, probes/drawn_probe.py at Kabuki, camera 16's first pose). In round 17's clip a
woman (n:73) was listed from clip frame 2, 35 m from camera 16's lens, and drawn only from clip frame 7, in open
ground. drawn_probe tells drawn from listed: in one held instant it captures the shot, takes every character's
meshes off (all skinned mesh components, the proxy included), captures again and puts them back; a person the game
draws changes its box, one that does not change is not drawn (or hidden: look at its crops). Its listing adds the
targeting query and the session's remembered entities to GetEntitiesAroundObject (whose 128 entities count props),
so the people near the rig are all there (160 within 60 m, about 75 in camera 16's view), tracked by entity id.
Four held visits of 8 steps each: no entity id appears or goes after the pre-roll (so nobody spawns or despawns),
yet in the three looked at in the pictures one to four people 28-62 m from the lens change between drawn and not
drawn at one step, the others steady: with the pre-roll and each clip frame's shots as a take, two people 50-62 m out drawn from step 6
on and two at step 6 only; with the world stepped alternately at camera 00's view (facing away) and camera 16's, a
man by the police car drawn at step 0, gone at 1-6, back at 7 (so not the view the step is taken at); a woman
standing at a vending machine 28 m out, all 17 full meshes enabled, drawn at step 0 and gone from step 1 on (so not
the low-detail proxy), with the three options below set.
Not prevented by engine options Rendering UseSkinningLOD false, Animation MaxAngleCosineBetweenCameraAndEntity -1
(game: 0) and Rendering RoughCullingRejectionRange 1000 (game: 60) together, nor (less clearly) by AI LODUpdatePeriod
0.01 (game: 1 s). Far people's full
meshes cannot be forced: switched on, the game switches them off again within a frame (and a proxy switched off
stays off: the person vanishes). The two drop-outs at step 1 came right after the probe's first meshes-off/on cycle and
may be the probe's own doing (a visit without it, --no-toggle, showed no clear pop by eye: not settled); pop-ins after
the 6th step came in three visits and in the round-17 take, which takes no meshes off. Cause not found; cyberpunk-093
open.
Round 18 (2026-12-07, cyberpunk-093/102, Kabuki camera 16). A held visit run as a take (drawn_probe --take-like
--no-toggle: the pre-roll and every clip frame's other cameras before camera 16, no meshes taken off, 8 steps), its people
followed by place instead of by entity id (probes/drawn_spots.py): about eight crowd entities 37-61 m from the lens swap
places with each other at every 1/30 s step. Each place moves on smoothly at walking pace, but the entity holding it (and
with it the appearance) is another one each step, the same entity 8-30 m away the next; 7-10 such jumps per step, every
step. Each of those places is behind an ad kiosk, a pole or a wall, or on the lower level, and nobody shows there in any
step (drawn_spots' crops). With the camera kept at one view the same crowd jumps once at the first step after the hold (10
entities, 72-126 m) and then stays put (held_driver, 2026-12-07), as round 14 found with the crowd off: the crowd system
re-places its out-of-sight people when the views change, though it spawns nobody. Followed by entity id, such a person
looks drawn at one step, gone for six and back at the seventh (round 17's probe visits); followed by place, the listing
gains or loses someone behind a kiosk at clip frame 2 (cyberpunk-102). So the pre-roll's steps (the take's cameras in
turn) now take out every non-quest crowd character that moves over pool_cut_m in one step (session command pool_cut),
up to pool_cut_tail steps before clip frame 1. A second visit with it: 5 taken out in the pre-roll, then no jump over 2 m
and no place changing holder over 8 steps (people in view 52, none switching drawn state: drawn_steps flagged only a near
walker passing in front of others). Since QC round 19 the first clip step's line in steps.jsonl lists each one taken
out (pool_cut_where: position, jump, appearance); a Kabuki ring sample, 2026-12-08: 11 of 123 crowd characters, jumps
2.95-117 m, all 39-70 m from the rig (beyond npc_tracks' 40 m reach but one), so none was a walker in the plaza.
Round 20 (2026-12-08, cyberpunk-111, Cherry camera 00): a man was drawn at the head of the stairs from clip frame 7 on,
not at 6, and the take's listing (taken right after each step, before the shots) held him only from clip frame 8 (n:77,
38.3 m from the rig centre, projected at 0.495, 0.053 of camera 00, where the picture shows him). The listing remembers
every person its queries ever found within 60 m of the parked player; he was in none of them over the 60 pre-roll
steps and clip frames 1-7, though 38.5 m from the player. So he was put there (or re-placed from beyond the remembered
reach) after the pre-roll's pool_cut had stopped (pool_cut_tail) and after clip frame 7's listing. Not reproduced in two
visits (drawn_probe --take-like at camera 00, 10 steps: 193 people by entity id, none new or gone, none moving over 1 m
in a step; the stair head nearly empty). So pool_cut now runs at every clip step too (setting pool_clip "cut"): right
after the step, before any shot, crowd characters that jumped over pool_cut_m and non-quest people not in a vehicle
that are new within pool_clip_new_m (50 m) of the player are taken out; before the next step, people new since then
(arrived during the clip frame's shots, perhaps drawn) are only counted (pool_late). steps.jsonl per clip step:
pool_step_cut, pool_step_new, pool_step_where, pool_late, pool_late_where.
A replay of round 20's Cherry clip with it: 2 crowd characters re-placed 73-87 m during the clip taken out (clip frames 13
and 19), npc_tracks pops 1 -> 0. A replay of round 20's Kabuki clip showed what it missed: in camera 16 a nurse not on
the upper walkway (about 0.405, 0.159) at clip frame 1, there from 2, and a homeless woman in her place from 14; both
arrived during a clip frame's shots, while held. The session's queries were the gap: around the parked player at Kabuki
GetEntitiesAroundObject returns its 128 entities already within 40 m (54 people), and within 60 m 27 people, not the
nearest, the targeting query 128 parts, while Game.GetEntityList holds 160 people within 72 m (993 entities, 7 ms to
go through). So the session now remembers every person and vehicle of the world from Game.GetEntityList (the
obstacles listing too, within its reach), pool_cut follows people over the whole world (one re-placed from far away is
a jump, not a newcomer), and in the clip the same check runs right before every shot's settle frames (pool_shot_cut
in steps.jsonl and in the shot's capture log line), so someone put in view as the camera moves is out before the
picture. Even with the whole world followed, newcomers turned up during clip frame 2's shots at Kabuki, at
(-1199.6..-1199.9, 1991-1992, 11.8), 44 m west of the rig: a spawn, though Crowd Enabled is false. Crowd
AppropriateMinLastSeenTime and DespawnLastSeenMinTime at 1,000,000 s while held (game: 10 and 20) did not stop the
re-placements in held visits at Kabuki camera 16 (drawn_probe --take-like, pool_cut off, 10 steps: 26 and 14 jumps
with the game's values, 0 and 9 with them), so they are not set.
With all of it (2026-12-08, replays of round 20's clips): Kabuki 3 taken out at the first clip step, then none, no newcomer,
nobody late; npc_tracks 74 tracks, no flags, no events; camera 16's walkway empty in every clip frame. Cherry 1 at the
first clip step and 1 before a shot of clip frame 2 (re-placed 70 m to behind the stair crest of camera 00), then none;
npc_tracks pops 0; temporal_flicker pops 0 in every camera; track_crops 0 flagged of 19 in camera 00.

HUD: the UI's "Empty" game context removes all of it (minimap, quest tracker, calls, hints).

Saving is locked by the loader mod whenever a save is loaded, so nothing the adapter does (moving
the player, the clock) reaches the player's own save slots.

Scripts: Cyber Engine Tweaks gives Lua mods no coroutines and no files outside the mod's own
folder, so the loader is a mod of ours with the exchange folder inside it (paths.py) and session
commands that take several frames answer later (cam_session.lua).

World frame (checked in game): metres, right-handed, +Z up, yaw counter-clockwise from +Y
(north), so forward = (-sin h, cos h, 0), the same as RDR2 and GTA V.

Linux: the same game under Proton on a headless display (capture/host; nothing in this file
knows). Measured on a CoreWeave node, 2026-11-23 (RTX PRO 6000, driver 580.105.08, GE-Proton11-12,
Xvfb 2560x1440, no DLSS 5), at the Cherry Blossom Market at noon unless said:
- held world: 0.000000000 s of simulation time over 480 frames (Badlands); one simulation time
  over the 345 shots of a near sweep that took 43.2 min;
- camera: rendered pose 0.02 mm and 0.000 degrees off the asked one; the sweep's poses 0, 172 and
  344 within 0.1 mm of the Windows take's, from the same solved rig (the scene's 66,000 rays
  answer alike: 38,587 hits, the same room grid);
- time steps: 29 steps of a 30-clip-frame take within 0.0017 ms of 1/30 s, every clip frame's
  shots at one simulation time;
- colours: the add-on's frame and a grab of the X display at one held instant differ by 0.19
  levels of 255 (11.22 with red and blue swapped);
- clock plug-in: both modules hooked under Wine; one pose captured five times, 4 frames apart,
  had 4.01% of pixels differing by more than 12 with the clock running and 0.24% with it held
  (Badlands at night, one frame per capture);
- near sweep: roughness 5.14, brightness jitter 0.069, 10.6% of pixels over 12
  (tools/sweep_flicker.py; Windows, same rig and settings: 4.38 and 0.045), no hot spot in the
  map; exposure lock 0.621 / 49.52 / 49.47 (Windows 0.642 / 51.19 / 51.02); no health problem
  and no recapture in 345 and in 89 shots;
- speed: 7.28 s per shot (Windows 2.50), 17 to 18 frames/s running and 25 to 26 held, with the
  game on 4 CPU cores (a Slurm job of 8 CPUs, which were 4 cores' threads); 5.59 s per shot, 28
  running and 36 to 38 held on 8 cores (the same job with --hint=nomultithread; BACKLOG).

Settings (job settings "adapter"):
    settle          frames between a camera move and its capture (120: see Settle below)
    first_settle    frames on the first shot (240)
    clock_settle    frames after setting the clock (240)
    park_depth      metres the hidden player is parked under the ground (12)
    populate_s      seconds the world runs after a teleport, so people and traffic arrive (15)
    step_dilation   the largest time dilation during a time step when the clock is not held (0.1; it
                    shrinks as the target nears). With hold_clock the clock alone sets the pace (Time steps)
    check_settings  refuse to capture unless the game is on the capture settings (settings.py;
                    the installer writes them into the game's settings file) (True)
    pose_tolerance_m    how far the rendered camera may be from the pose asked for (0.005)
    render_size     the size the game renders at ([2560, 1440]; [3840, 2160] keeps a rig's narrower
                    cameras at full detail when it also has wider ones, at 2.25 times the pixels)
    output_size     the size of a captured frame ([2560, 1440])
    render_vfov     the vertical field of view everything is rendered at, degrees. A take sets it
                    to its widest camera (prepare_take) and a preview to its own; 76 otherwise
    lock_exposure   how a take's exposure is held: "meter" (auto-exposure settled on the median-bright
                    of meter_views of the take's views, held by the held real-time clock; needs
                    hold_clock), True (a forced value reproducing the first shot, by bisection: the
                    method until 2026-12-02), False (auto-exposure as the first shot left it, held by
                    the clock). Default "meter"
    meter_views     views of the take metered for lock_exposure "meter" (7, spread over its shots)
    accumulate      frames averaged into each shot (8), accumulate_gap frames apart (4): the path
                    tracer's noise differs from frame to frame, so a shot of one frame flickers
                    against its neighbours in a sweep, most in reflections. 8 instead of 4 (2026-11-24,
                    tools/hold_step_check.py at Badlands, 10 steps): roughness between clip frames
                    0.54/0.44 to 0.46/0.30, brightness jitter 0.05 to 0.02, 12% more frames per shot
    engine_options  engine options set while a session runs, {"Category/Path Key": value} (the names
                    GameOptions.Dump lists), given back when it ends (none)
    bloom           the engine's bloom (Developer/FeatureToggles/Bloom) during a session (False). It is a
                    screen-space glow of bright pixels, so a light's halo depends on where it sits in the
                    frame: QC round 6-7 (cyberpunk-039) found a blown-out starburst on a car's headlight in
                    two poses of a Kabuki sweep and not in the others of the same instant. Off, at the Cherry
                    Blossom Market (2026-12-04, probes/options_probe.py, two sweep poses in one held instant):
                    the halos around signs and lights go and the whole frame is 3.7 levels of 255 darker
                    (66.7 -> 63.0), the veil the glow laid over it. Developer/FeatureToggles/ImageBasedFlares
                    (on) changed nothing beyond the renderer's noise (1.4-2.0 levels, no structure)
    restir_gi       the path tracer's ReSTIR GI during a session (False; see Settle)
    settle_far      frames before a shot after a far camera move, and before every clip shot after time steps (420;
                    see Settle)
    step_settle     frames at the step's view after a time step, before the next shot (600; 0: none; see Settle)
    neutral_frames  frames looking straight up from a clip shot's position before it (30; 0: none; see Settle)
    far_m, far_deg  a camera move further than this is far (0.5 m, 15 degrees)
    devices_off_m   devices within this many metres are switched off while the subject is hidden
                    (60; 0 leaves them on): their screens, holograms and blinking lights run on
                    real time and would differ from shot to shot
    devices_keep    device classes (name parts) devices_off leaves on (["TrafficLight", "CrossingLight"]). Switched
                    off, a traffic or crossing light plays its short-circuit burst of sparks, which the hold then keeps
                    in the air for the whole take (QC round 16, cyberpunk-040/079/100, 2026-12-07, Kabuki: the 'sparks
                    from the electric box on the utility pole' were the pole's TrafficLight and CrossingLight, switched
                    off 30 frames before the hold; probes/held_driver.py, sweep pose 133, world held: switched on again
                    they burst once more, and 90 steps of 1/30 s later the air is clear, the crossing light lit). They
                    change on game time, which the take steps; two shots of one held instant with them on differed in
                    0.056% of pixels by over 12 levels
    chunk_cut       chunks (sub-meshes, by index) taken off every mesh component of that mesh resource (by hash) within
                    devices_off_m of the player while the subject is hidden, put back when it is shown
                    ({"10850195496402339310": [1]}). For parts that animate on world time with their device switched
                    off. QC round 18 (cyberpunk-106, 2026-12-07, probes/held_driver.py at the Cherry Blossom Market,
                    camera 00's first pose): the orange machine at camera 00's left is the fast-travel terminal
                    (DataTerm, appearance data_term_data_terminal_b_kitsch), switched off (IsON false); the cyan bar
                    on its top is chunk 1 of its body mesh (Component0, entPhysicalMeshComponent, the hash above), and
                    its brightness jumps from one 1/30 s step to the next and lights the machine's body with it
                    (round 18's clip: bar mean G 102-212, R 2-105 over 30 clip frames; held: G 184, 182, 174, 171, 154
                    over five captures one step apart; 157.3/156.6/157.8 in three captures of one instant, so views of
                    a clip frame agree). Not the projector dome (holographic_projector_a off: unchanged). Chunk 1 off
                    leaves the bar's dark slot (57.2-57.5 over five captures and five steps); chunks 0, 2-5 off one at a time
                    left the bar lit. A replay of round 18's Cherry clip with it (probes/replay_take.py, 30 clip frames, chunks_cut 1):
                    the bar's pixels in camera 00 G 102.3-211.8 (largest step 65.6) -> 33.6-34.7 (0.74); the terminal
                    in camera 00 has no pixel varying over 12 across the clip (0.073% before); camera 00 roughness
                    0.493 -> 0.479 (tools/temporal_flicker.py)
    pool_cut_m      during the take loop's pre-roll, crowd characters (non-quest) within devices_off_m that move more than this
                    in one step are taken out of the world, before clip frame 1 (2.0; 0: off); not in the last pool_cut_tail
                    (10) pre-roll steps. The crowd system's out-of-sight people, swapping places at every step (What is drawn in
                    a held world, round 18). The first clip step's line in steps.jsonl says how many (pool_cut, pool_seen)
                    and, since QC round 19, where each was when taken out (pool_cut_where: "x,y,z,jump m,appearance")
    pool_clip       the same during the clip's steps (QC round 20, cyberpunk-111): "cut" (right after each clip step, before
                    its shots, crowd characters that jumped over pool_cut_m and non-quest people not in a vehicle that are
                    new within pool_clip_new_m of the player are taken out), "watch" (only counted), "" (off). Before
                    each clip step, people new since the last step (arrived during the clip frame's shots) are counted
                    and kept. steps.jsonl per clip step: pool_step_cut (jumpers taken out), pool_step_new (newcomers
                    taken out, or counted with "watch"), pool_step_where, pool_late, pool_late_where
    pool_clip_new_m the reach of pool_clip's newcomers, metres from the parked player (50.0: past npc_tracks' 40 m)
    lock_white_point    with DLSS 5 installed (`capture install cyberpunk --optiscaler`), hold its white
                    point for the take at what its meter settled on for the first shot (True). Left
                    on Automatic it meters every view, as an auto-exposure would: 1.10x to 2.00x
                    across 8 views of one frozen instant at the Cherry Blossom Market, the game's
                    exposure locked; held, it stayed at one value for every shot
                    (adapters/common/optiscaler_live.py)
    hold_clock      hold the real-time clock while a take is captured (True; see Real-time clock)
    clock_mask      which clocks are held between steps, the plug-in's hex mask (bit 8 x module + function;
                    modules in capture_clock.ini's order: the exe 0, Bink 1); none: all. During a
                    step every clock is slowed with the world
    clock_scale     how fast the held clock runs (0.0002; 0 makes the game quit)
    census_m        when the world is first held, the parked player is moved this far to eight sides and back and
                    every person and vehicle the queries find from there is remembered for the take (25; 0: off).
                    A query returns at most 128 entities, the nearest first: at the Cherry Blossom Market 71
                    people from the spot, 143 with four sides at 25 m (2026-12-05); people 22-38 m out were
                    first listed at clip frame 2 (QC round 10, cyberpunk-037: 10 of them). Replays of round 10's
                    Cherry clip, clip frames 1-4 (probes/replay_take.py): people listed at clip frames 1/2 and those
                    first listed at 2 (tools/npc_tracks.py pops): round 10 63/73, 10 pops; four sides 75/79, 4 pops;
                    eight sides 86/88, 2 pops (33 and 35 m out, near the 40 m reach)
    redress         {appearance name part: appearance} for characters with no real counterpart, applied when the world
                    is first held ('-' removes the character; {} none). Default: Badlands' chrome dolls doll_09 and
                    doll_05 -> doll_07 (People with no real counterpart)
    redress_m       how far from the spot redress (and fx_cut) looks (60)
    fx_cut          name parts of characters' effects taken off their effect spawners when the world is first held,
                    and killed where playing (session command fx_cut; [] none). Default: the cigarette exhale effects
                    ("smoke_exhaust", "inhale_drug_exhale"; People with no real counterpart)
    dissolve_time   seconds an object's change of detail or look dissolves over (the engine's Rendering/DissolveTime,
                    0.5 in the game; 0.001, its floor, by default; None leaves the game's). See Dissolves
    shot_order      "fixed_first": every clip frame's shots in one order for the whole take, the fixed clip cameras
                    first (by their angle round the rig centre), then the moving ones, then sweeps (prepare_take,
                    _order_shots); None: the take loop's order, each shot by its own angle, which changes where a
                    moving camera crosses the +-180 degree wrap. Default "fixed_first" (Shot order)
    step_spin_deg   degrees a frame the camera turns round the vertical during a time step, so nothing stays behind the
                    view the world runs at (0: none; Mid-clip changes)
    step_camera     a clip camera of the take (e.g. near_temporal_16) whose first pose time steps and step_settle are taken
                    at instead of the metered view, when the take has it (None: the metered view)
    step_view       the name of a take's shot whose view time steps (and step_settle) are taken at instead of the metered
                    view, for probing (none)
    preroll_meter_steps  the last this many of the take loop's pre-roll steps (preroll_steps) are taken at the metered
                    view, as every clip step is (0: the pre-roll's own views throughout; Mid-clip changes)
    census_each_step  the census (census_m) again after every time step, the world held (False; What is drawn)
    glitch_recheck  frames before a fixed clip camera is shot again in the same instant when its shot differs from its
                    last clip frame in 12 or more 6x6 blocks (of 480x270) by over 24 levels; the shot closer to the
                    last clip frame is kept, both counts logged (glitch_recheck in the capture log) (0: off; 420
                    when probing). QC round 10, cyberpunk-071: Badlands' gas station canopy and front a black block
                    in camera 16 for one clip frame (round 10 at 8, 39 blocks in temporal_flicker's glitches; a
                    replay at 4, 37). Off by default since it repaired nothing: in a Badlands replay with it at 420
                    (2026-12-05) the drop-out came at clip frames 7 and 12 and was the same 420 frames later
                    (between 0); 22 rechecks in all, the rest a smoker's hand and head close to camera 16 (real
                    motion, alike in both shots), each costing about 25 s
    glitch_region   [x, y, w, h] (fractions of the frame): only this part of a fixed camera's picture is compared for
                    glitch_recheck (none: all of it); for probing one place
    glitch_clock_frames  when the shot again (glitch_recheck) is the same, frames the real-time clock runs with the
                    world held before a third shot (0: none); the clock's lead is taken off the next steps. Off:
                    in a Badlands replay with 30 (2026-12-05) the 16 rechecks (camera 16, clip frames 9-23, all the
                    smoker's head turning) ran the clock 16-17 s each at the game's ~2 frames/s, far more than
                    clock_carry takes off in a step (at most 3/4 of 1/fps), and the station did not drop out at
                    all, so whether a clock run brings it back is not known
    clock_carry     take what the held clock crept since the last step off the next step (True). Held at
                    clock_scale, the clock still runs 1/5,000 of real time, and a clip frame of three cameras
                    holds the world about 76 s, so screens and holograms moved about 15 ms on top of every
                    33.3 ms step: an ad at the Cherry Blossom Market typed its slogan at 1.46 times its speed
                    (QC round 10, cyberpunk-064). With it the step moves the clock by 1/fps less the creep and
                    the simulation by the whole step, at a time dilation up to 1/share (the game takes
                    dilations over 1). probes/clock_carry_probe.py, Cherry, 5 steps held 24 s each
                    (2026-12-05): the clock per step against the simulation 1.148 off, 0.935 on (1.000
                    expected; single readings scatter by 0.1), the simulation 33.3332-33.3337 ms either way
    hold_options    engine options set while the world is held, {"Category Key": value}, given back to the game's
                    values when it runs again ({"Crowd Enabled": False}: see Crowd)
    weather         the weather set and held at a location (24h_weather_sunny; "free" or "" leaves
                    the game's own, which may be a sandstorm)
"""
import math
import os
import shutil
import time

import numpy as np

from capture.adapter import Adapter, AdapterError
from capture.shots import FROZEN_KINDS

from ..common import mem, redlua, window
from ..common.optiscaler_live import OptiScalerLive
from . import launch, paths, settings as game_settings

HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_JOB = os.path.join(HERE, "lua", "jobs", "cam_session.lua")

# camrig/v1 (x, y up, z) -> game (x, -z, y): rig +Y (up) to game +Z, rig +Z to game -Y.
A = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]])

DEFAULTS = {"settle": 120, "first_settle": 240, "clock_settle": 240, "park_depth": 12.0, "populate_s": 15,
            "step_dilation": 0.1, "check_settings": True, "pose_tolerance_m": 0.005,
            "render_size": [2560, 1440], "output_size": [2560, 1440], "render_vfov": 76.0,
            "weather": "24h_weather_sunny", "devices_off_m": 60.0,
            # device classes devices_off leaves on: switched off they burst into sparks (QC round 16, cyberpunk-100)
            "devices_keep": ["TrafficLight", "CrossingLight"],
            # chunks (sub-meshes) taken off meshes within devices_off_m while held, by mesh hash: the fast-travel
            # terminal's cyan indicator bar flickers step to step with the terminal off (QC round 18, cyberpunk-106)
            "chunk_cut": {"10850195496402339310": [1]},
            # crowd characters that jump over pool_cut_m in one pre-roll step are taken out before clip frame 1 (QC
            # round 18, cyberpunk-093/102: the crowd system's out-of-sight people swapping places at every step)
            "pool_cut_m": 2.0, "pool_cut_tail": 10,
            # and during the clip's steps: jumpers and people new near the player taken out before the shots (QC
            # round 20, cyberpunk-111: a man drawn at the head of Cherry's stairs from clip frame 7, listed from 8)
            "pool_clip": "cut", "pool_clip_new_m": 50.0,
            "lock_exposure": "meter", "meter_views": 7, "accumulate": 8, "accumulate_gap": 4, "hold_clock": True, "clock_scale": 0.0002, "lock_white_point": True,
            "bloom": False, "restir_gi": False, "settle_far": 420, "far_m": 0.5, "far_deg": 15.0,
            "step_settle": 600, "neutral_frames": 30, "clock_carry": True,
            "census_m": 25.0, "census_each_step": False, "glitch_recheck": 0,
            "glitch_clock_frames": 0,
            # appearances with no real counterpart and what they are changed to when the world is first held
            # (QC round 12, cyberpunk-085: see People with no real counterpart above)
            "redress": {"sexworker_wa_doll_09": "service__sexworker_wa_doll_07",
                        "sexworker_wa_doll_05": "service__sexworker_wa_doll_07"},
            "redress_m": 60.0,
            # effects of characters within redress_m taken off when the world is first held: a smoker's exhale is a
            # saturated magenta (or cyan) cloud (QC round 16, cyberpunk-084/092: see People with no real counterpart)
            "fx_cut": ["smoke_exhaust", "inhale_drug_exhale"],
            "step_camera": None, "shot_order": "fixed_first",
            "dissolve_time": 0.001,
            # engine options while the world is held: the crowd system off, so it does not recycle its people
            # between clip frames (QC round 14, cyberpunk-037/082: see Crowd above)
            "hold_options": {"Crowd Enabled": False}}


def _rz(deg):
    h = math.radians(deg)
    return np.array([[math.cos(h), -math.sin(h), 0.0], [math.sin(h), math.cos(h), 0.0], [0.0, 0.0, 1.0]])


class CyberpunkAdapter(Adapter):
    name = "cyberpunk"
    capabilities = frozenset({"obstacles", "raycast"})
    min_fps = 15   # path tracing at 3840x2160: about 45 frames/s on an RTX 5090; a shot waits 40 frames
    # The light settles on a take's first steps (QC round 1, cyberpunk-005: Cherry Blossom Market's camera
    # 16 changed 3.98x as much from clip frame 1 to 2 as later; with 3 pre-roll steps Badlands' camera 00
    # still +0.65 levels at the first step, QC round 2), and a banner's texture and a shadow arrived at
    # clip frame 14 at Kabuki (round 2, cyberpunk-013/016): the take loop steps this many times before
    # clip frame 1, showing the take's cameras in turn during them (preroll_views; capture/runner.py)
    # One change to every camera mid-clip (QC rounds 2-3; Kabuki: a plain banner gets its full pattern, the
    # puddle's and cars' reflections of it change; Badlands: grass tufts re-posed, bush shadows redrawn)
    # came 0.57 to 1.23 s of game time after the world was first held (17 to 37 steps; 2026-11-26). Not
    # real time: 30 s held at the first pose inside the pre-roll (preroll_wait_s 30) only moved it
    # (Kabuki 15 -> 9, Badlands 26 -> 23). Nor game time at the rig: with 60 pre-roll steps (2 s) Badlands'
    # grass change came at the first step and Kabuki's banner at clip frame 16 (Cherry: camera 00 -0.9 at
    # 12). Nor the engine streaming for the player parked underground: Streaming/Culling Enabled and
    # VisibilityQuery false (setting engine_options), Kabuki's banner at clip frame 10 (2026-11-30). It is the
    # held real-time clock (hold_clock false: no change in the clip; BACKLOG has the numbers and the cost
    # at Cherry Blossom's screens, which keeps the clock held by default). The 60
    # steps stay: Badlands' fixed cameras flicker half as much with them (brightness jitter 0.098 -> 0.044).
    preroll_steps = 60
    preroll_views = True
    # At the start of a take, people standing within 1.5 m in front of a camera, inside its view, are
    # deleted too (capture/runner.py; QC round 3, cyberpunk-021: a walker 1.0-1.5 m in front of two
    # Kabuki cameras for half the clip)
    obstacle_front_m = 1.5

    def __init__(self, settings=None):
        super().__init__(dict(DEFAULTS, **(settings or {})))
        self.exchange = paths.exchange()
        self.sess = None
        self.hwnd = None
        self.subject_hidden = False
        self.frozen = False
        self.last_size = None
        self.applied = None        # what settings.apply answered when the session opened
        self._pose_asked = None    # (pos, right, fwd, up, vfov) of the last pose set
        self._jumped = True        # the camera went far (far_m, far_deg) since the last shot (settle_far)
        self._stepped = False      # a time step since the last shot (step_settle)
        self._clip_shot = False    # the camera set is a clip's (not a sweep's): neutral_frames before it
        self._steps_taken = 0      # time steps since the take began (a clip's shots then all wait settle_far)
        self._time_ahead = 0.0     # how far the steps of this take have run past their sum (advance carries it)
        self._stood = None         # where the player stood before it was parked
        self._last_scale = None    # the crop scale of the last frame finished
        self.devices = None        # what the last "devices off" answered
        self.chunks_cut = None     # mesh components whose chunks "chunks off" took off (setting chunk_cut)
        self.exposure = None       # the exposure lock of the take, if any
        self.engine_options = {}   # engine options set for the session (setting engine_options), as the game reads them back
        self._pose_fix = np.zeros(3)   # a steady offset of the rendered camera, made up for (recover)
        self.clock_held = False    # the real-time clock held by our clock plug-in
        self._clock_extra = 0.0    # real seconds the clock ran with the world held (glitch_clock_frames): clock_carry
        self._last_clip = {}       # per clip camera, its last shot (pose, 480x270 picture): glitch_recheck
        self._held_since = None    # when the clock was last held (time.time()): it creeps at clock_scale since
        self.last_clock_share = 1.0   # the share of the last step the held clock moved (clock_carry)
        self.clock = None          # what the clock plug-in last answered
        self.dlss5 = OptiScalerLive(os.path.join(paths.bin_dir(), "plugins"))   # DLSS 5, if installed
        self.white_point = None    # DLSS 5's white point held for the take, if any

    # --- lifecycle -------------------------------------------------------------------------
    def _heartbeat(self):
        """The loader's heartbeat if it is fresh, else None. ingame=1 once a save is loaded and
        the world is running."""
        if redlua.heartbeat_age(self.exchange) > 5:
            return None
        return redlua.read_kv(os.path.join(self.exchange, "heartbeat.txt"))

    def _running(self):
        try:
            mem.find_pid(paths.EXE_NAME)
        except RuntimeError:
            return False
        hb = self._heartbeat()
        # a heartbeat not written for 30 s is a hung game, to be restarted (a Kabuki job after a 48-minute
        # sweep found the loader stale and failed instead, 2026-12-01)
        return bool(hb) and hb.get("ingame") == "1" and redlua.heartbeat_age(self.exchange) < 30

    def ensure_ready(self, restart=True):
        if self._running():
            return
        if not restart:
            raise AdapterError("Cyberpunk 2077 is not running with a save loaded and our loader mod "
                               "(no heartbeat with ingame=1 in %s)" % self.exchange)
        try:
            launch.start(self.exchange, tuple(self.settings["render_size"]))
        except RuntimeError as e:
            raise AdapterError("game restart failed: %s" % e)

    def _window(self):
        self.hwnd = window.find_game_window(mem.find_pid(paths.EXE_NAME), paths.WINDOW_CLASS)
        for _ in range(120):
            if not self.hwnd or window.focus(self.hwnd):
                return
            time.sleep(1.0)
        raise AdapterError("could not bring the game window to the front")

    def open(self):
        window.keep_awake()
        self._window()
        render = tuple(int(v) for v in self.settings["render_size"])
        if self.sess is None:
            self.sess = redlua.Session(self.exchange, SESSION_JOB, idle_s=900, timeout_s=12 * 3600, staged=True)
            if self.sess.state.get("saving_locked") != "1":
                self.close()
                raise AdapterError("saving is not locked in the game; not touching the world "
                                   "(see lock_saves in adapters/cyberpunk/lua/capture_mod/init.lua)")
            if self.settings.get("check_settings"):
                self.applied = game_settings.check(self.sess, self.exchange, game_settings.profile(render))
                if self.applied["different"]:
                    self.close()
                    raise AdapterError("the game is not on the capture settings (%s); close it and run: capture install "
                                       "cyberpunk --only settings" % ", ".join(
                                           "%s is %s, not %s" % (n, has, want) for _, n, want, has in self.applied["different"]))
            # engine options for this session (setting engine_options, "Category/Path Key": value), given back
            # when the session ends (the session job's option command)
            self.engine_options = {}
            opts = dict(self.settings.get("engine_options") or {})
            if not self.settings.get("bloom", True):
                opts.setdefault("Developer/FeatureToggles Bloom", False)
            if not self.settings.get("restir_gi", True):
                opts.setdefault("Editor/ReSTIRGI Enable", False)
            if self.settings.get("dissolve_time") is not None:
                # LOD and appearance changes dissolve over this many seconds of the real-time clock (Dissolves)
                opts.setdefault("Rendering DissolveTime", "%.6f" % float(self.settings["dissolve_time"]))
            for name, value in opts.items():
                cat, key = name.split(" ", 1)
                if isinstance(value, bool):
                    value = "true" if value else "false"
                self.engine_options[name] = self.sess.cmd("option", "set %s %s %s" % (cat, key, value)).get("option")
        if self.hwnd and not window.set_client_size(self.hwnd, *render):
            raise AdapterError("the game window is %s, not %s" % (window.client_size(self.hwnd), render))
        self._close_menus()
        self._set_render_fov()

    @staticmethod
    def _menu_open(st):
        if st.get("menu") == "1" or st.get("paused") == "1":
            return True
        # the inventory held the world (time dilation 1e-6) without saying it is a menu (2026-11-22)
        return st.get("frozen") != "1" and float(st.get("dilation", 1)) < 0.5

    def _close_menus(self):
        """A game menu (pause, inventory, map...) holds the world and shows its own camera; it was
        found open after a start and after the window lost focus. Esc closes one level of it."""
        st = self.sess.cmd("state")
        for _ in range(4):
            if not self._menu_open(st):
                return
            if self.hwnd:
                window.focus(self.hwnd)
                window.press(self.hwnd, "Esc")
            time.sleep(1.5)
            st = self.sess.cmd("wait", 10)
        raise AdapterError("a game menu stays open (paused=%s menu=%s dilation=%s)"
                           % (st.get("paused"), st.get("menu"), st.get("dilation")))

    def prepare_take(self, shots):
        """Called by the take loop before the subject is hidden: the camera goes to the widest
        field of view of the take's shots while the world still runs."""
        widest = max(float(s["vfov_deg"]) for st in shots["steps"] for s in st["shots"])
        if self.settings.get("shot_order") == "fixed_first" and len(shots["steps"]) > 1:
            self._order_shots(shots)
        self._shots_by_name = {s["name"]: s for st in shots["steps"] for s in st["shots"]}
        cam = self.settings.get("step_camera")
        self._step_cam_shot = None
        if cam and len(shots["steps"]) > 1:
            for s_ in shots["steps"][0]["shots"]:
                if ("_%s_" % cam) in str(s_.get("name")) and s_.get("kind") not in FROZEN_KINDS:
                    self._step_cam_shot = s_
                    break
        self.settings["render_vfov"] = widest
        self._set_render_fov()
        every = [s for st in shots["steps"] for s in st["shots"] if all(k in s for k in ("pos", "right", "fwd", "up"))]
        n = max(1, int(self.settings.get("meter_views") or 7))
        self._meter_shots = [every[int(round(i * (len(every) - 1) / max(n - 1, 1)))] for i in range(min(n, len(every)))]

    @staticmethod
    def _order_shots(shots):
        """Every clip frame's shots in one order for the whole take (shot_order "fixed_first"): the fixed clip
        cameras first, in the order of their angle round the rig centre, then the moving ones (by the angle of
        their first pose), then the sweeps as the take loop ordered them. The take loop sorts a clip frame's shots
        by each shot's own angle, so a moving camera crossing the +-180 degree wrap changes the order, and a shot's
        picture depends on the view shot before it (Settle; QC round 13, cyberpunk-088). With this every fixed
        camera has the same predecessor in every clip frame, clip frame 1 included. Changes shots in place."""
        centre = shots.get("placement", {}).get("rig_center_world") or [0.0, 0.0, 0.0]
        first, moving = {}, set()
        for st in shots["steps"]:
            for s in st["shots"]:
                if s.get("kind") in FROZEN_KINDS or not s.get("uses"):
                    continue
                cam = s["uses"][0]["camera"]
                if cam not in first:
                    first[cam] = s
                elif (np.linalg.norm(np.asarray(s["pos"], float) - np.asarray(first[cam]["pos"], float)) > 1e-3
                      or np.linalg.norm(np.asarray(s["fwd"], float) - np.asarray(first[cam]["fwd"], float)) > 1e-4):
                    moving.add(cam)

        def key(cam):
            p = first[cam]["pos"]
            return (1 if cam in moving else 0, math.atan2(p[1] - centre[1], p[0] - centre[0]), cam)

        for st in shots["steps"]:
            idx = {id(s): i for i, s in enumerate(st["shots"])}
            st["shots"].sort(key=lambda s: (1, (), idx[id(s)]) if s.get("kind") in FROZEN_KINDS or not s.get("uses")
                             else (0, key(s["uses"][0]["camera"]), 0))

    def _set_render_fov(self):
        """The one field of view everything is rendered at; it only arrives while the world runs."""
        want = float(self.settings["render_vfov"])
        st = self.sess.cmd("state")
        if abs(float(st["rendered_fov"]) - want) < 1e-3:
            return
        if st.get("frozen") == "1":
            raise AdapterError("the field of view is %s, not %s, and cannot change in a held world" % (st["rendered_fov"], want))
        self.sess.cmd("fov", "%.6f" % want)
        for _ in range(60):
            if abs(float(self.sess.cmd("wait", 20)["rendered_fov"]) - want) < 1e-3:
                return
        raise AdapterError("the field of view did not arrive at %s (it is %s)" % (want, self.sess.state["rendered_fov"]))

    def _finish(self, src, dst, vfov_deg):
        """Cuts a shot of vfov_deg out of the middle of a rendered frame and writes it at the
        output size. Returns (crop scale, rendered frame size)."""
        from PIL import Image
        scale = math.tan(math.radians(float(vfov_deg)) / 2) / math.tan(math.radians(float(self.settings["render_vfov"])) / 2)
        if scale > 1.0005:
            raise AdapterError("a shot asks for %.2f degrees, wider than the %.2f the game renders (adapter setting render_vfov)"
                               % (vfov_deg, self.settings["render_vfov"]))
        scale = min(scale, 1.0)
        with Image.open(src) as img:
            w, h = img.size
            box = (w * (1 - scale) / 2, h * (1 - scale) / 2, w * (1 + scale) / 2, h * (1 + scale) / 2)
            out = img.convert("RGB").resize(tuple(int(v) for v in self.settings["output_size"]), Image.LANCZOS, box=box)
        out.save(dst, format="BMP")
        os.remove(src)
        self._last_scale = scale
        return scale, [w, h]

    def close(self):
        if self.sess is not None:
            try:
                if self.frozen or self.subject_hidden:
                    self.hide_subject(False)
            except Exception:
                pass
            self.sess.end()
            self.sess = None
            self.frozen = self.subject_hidden = False

    def render_settings(self):
        out = {"window_client_size": window.client_size(self.hwnd), "frame_size": self.last_size,
               "render_vfov_deg": float(self.settings["render_vfov"]),
               "reshade_preset": None, "settle_frames": self.settings["settle"],
               "freeze": "time dilation near zero (the engine reports 1e-6)",
               "park_depth_m": float(self.settings.get("park_depth") or 0)}
        if getattr(self, "census", None) is not None:
            out["census_known"] = self.census
        if getattr(self, "redressed", None) is not None:
            out["redressed"] = self.redressed
        if getattr(self, "fx_cut", None) is not None:
            out["fx_cut"] = dict(self.fx_cut)
        if self.devices:
            out["devices_switched_off"] = int(self.devices.get("devices_off", 0))
        if self.chunks_cut is not None:
            out["chunks_cut"] = self.chunks_cut
        if self.exposure:
            out["exposure_lock"] = dict(self.exposure)
        if self.engine_options:
            out["engine_options"] = dict(self.engine_options)
        if getattr(self, "hold_options", None):
            out["hold_options"] = dict(self.hold_options)
        out["frames_per_shot"] = int(self.settings.get("accumulate") or 1)
        if self.clock_held and self.clock:
            out["realtime_clock"] = {"held_by": "capture_clock.asi", "scale": float(self.clock.get("scale", 0)),
                                     "modules": [self.clock[k] for k in sorted(self.clock) if k.startswith("module")]}
        if self.white_point is not None:
            out["dlss5"] = {"white_point_held": self.white_point, "by": "OptiScaler DLSS 5 fork, WhitePointSource=0"}
        if np.any(self._pose_fix):
            out["camera_offset_made_up_m"] = [round(float(v), 4) for v in self._pose_fix]
        if self.applied:
            out["game_settings"] = {"%s %s" % k: v for k, v in self.applied["values"].items()}
        return out

    # --- conventions -------------------------------------------------------------------------
    def rig_rotation(self, facing_deg):
        # Rig subject faces +Z, which A sends to game -Y; turn by facing + 180 so it faces
        # the game heading facing_deg.
        return _rz(facing_deg + 180.0) @ A

    def heading_basis(self, heading_deg):
        h = math.radians(heading_deg)
        return (-math.sin(h), math.cos(h), 0.0), (math.cos(h), math.sin(h), 0.0), (0.0, 0.0, 1.0)

    # --- development -------------------------------------------------------------------------
    def eval(self, code, timeout=60):
        """Runs Lua in the game (the session job's eval command); returns its output text."""
        with open(os.path.join(self.exchange, "eval_in.lua"), "w", encoding="utf-8", newline="\n") as f:
            f.write(code)
        self.sess.cmd("eval", timeout=timeout)
        with open(os.path.join(self.exchange, "eval_out.txt"), encoding="utf-8", errors="replace") as f:
            return f.read()

    # --- the world ---------------------------------------------------------------------------
    def subject_state(self):
        st = self.sess.cmd("state")
        p = list(self._stood) if self._stood else list(redlua.vec(st["player"]))
        return {"position": self.ground_point(p), "facing_deg": float(st.get("player_heading", 0.0)),
                "clock": st.get("clock"), "title": self.place_title(p)}

    def go_to(self, position, facing_deg):
        if self.subject_hidden or self.frozen:
            self.hide_subject(False)
        r = self.sess.cmd("teleport", "%.4f %.4f %.4f %.4f" % (position[0], position[1], position[2] + 0.1, facing_deg),
                          timeout=300)
        if r.get("loaded") != "true":
            raise AdapterError("the scene did not load around %s" % (position,))
        self.sess.cmd("wait", 120)
        if self.settings.get("weather") and self.settings["weather"] != "free":
            self.set_weather(self.settings["weather"])
        # people and traffic stream in around a new spot over the next seconds
        time.sleep(float(self.settings.get("populate_s") or 0))

    def set_weather(self, name):
        """Changes to a weather type at once and holds it (24h_weather_sunny, _light_clouds,
        _cloudy, _heavy_clouds, _fog, _rain, _toxic_rain, _pollution, _sandstorm; the prefix may be
        left out); "free" lets the game choose again. Through Codeware."""
        if name.lower() == "free":
            return self.sess.cmd("weather", "free")["weather"]
        full = name if name.startswith("24h_weather_") else "24h_weather_" + name.lower()
        got = self.sess.cmd("weather", full)["weather"]
        for _ in range(20):
            if got == full:
                break
            got = self.sess.cmd("wait", 30) and self.sess.cmd("weather", "state")["weather"]
        if got != full:
            raise AdapterError("the weather did not change to %s (the game has %s)" % (full, got))
        if not self.frozen:
            self.sess.cmd("wait", 120)   # the sky and the light follow
        return got

    def ground_point(self, position):
        g = self.sess.cmd("ground", "%.4f %.4f %.4f" % (position[0], position[1], position[2]))
        z = float(g["ground_z"]) if g["ground_found"] == "true" else float(position[2])
        return [float(position[0]), float(position[1]), z]

    def set_clock(self, hhmm):
        hh, mm = (int(v) for v in hhmm.split(":"))
        clock = self.sess.cmd("clock", hh, mm)["clock"]
        if not self.frozen:
            self.sess.cmd("wait", self.settings["clock_settle"], timeout=120)
        return clock

    def hide_subject(self, hidden):
        """Takes the player (and the HUD) out of the pictures: the world is held and the player
        parked under the ground, which only a held world allows (a running one lets it fall).
        Showing it again puts it back and lets the world run."""
        self._pose_fix = np.zeros(3)
        if hidden:
            st = self.sess.cmd("state")
            if st.get("parked") != "1":
                self._stood = redlua.vec(st["player"])
            self.sess.cmd("hud", 0)
            if float(self.settings.get("devices_off_m") or 0) > 0:
                # before the hold: a device goes dark over a moment of world time
                self.devices = self.sess.cmd("devices", ("off %.1f " % float(self.settings["devices_off_m"]))
                                             + " ".join(self.settings.get("devices_keep") or []))
                cut = self.settings.get("chunk_cut") or {}
                if cut:
                    # parts that keep animating with their device off (cyberpunk-106), from where the player stands
                    r = self.sess.cmd("chunks", "off %.1f %s" % (float(self.settings["devices_off_m"]), " ".join(
                        "%s=%s" % (h, ",".join(str(int(k)) for k in ks)) for h, ks in sorted(cut.items()))), timeout=60)
                    self.chunks_cut = int(r.get("chunks_cut", -1))
                self.sess.cmd("wait", 30)
            self.sess.cmd("freeze")
            self.sess.cmd("wait", 5)
            self._hold_options(True)
            self._park()
            if float(self.settings.get("census_m") or 0) > 0:
                # the obstacle queries see at most 128 entities, the nearest first: what they find from the parked
                # player moved to eight sides is remembered for the take (cyberpunk-037), then parked again
                r = self.sess.cmd("census", "%.1f" % float(self.settings["census_m"]), timeout=60)
                self.census = int(r.get("census_known", -1))
                self._park()
            rules = self.settings.get("redress") or {}
            if rules:
                # characters whose appearance has no real counterpart get another one of their own (QC cyberpunk-085)
                r = self.sess.cmd("redress", "%.1f %s" % (float(self.settings.get("redress_m") or 60.0),
                                  " ".join("%s=%s" % (k, v) for k, v in sorted(rules.items()))), timeout=60)
                self.redressed = r.get("redress_list", "")
            cut = self.settings.get("fx_cut") or []
            if cut:
                # characters' effects with no real counterpart: a smoker's magenta exhale (QC cyberpunk-084/092)
                r = self.sess.cmd("fx_cut", "%.1f %s" % (float(self.settings.get("redress_m") or 60.0), " ".join(cut)),
                                  timeout=60)
                self.fx_cut = {"chars": int(r.get("fx_cut_chars", -1)), "effects": int(r.get("fx_cut_effects", -1))}
            self.frozen = True
        else:
            self._hold_clock(False)
            self._unlock_exposure()
            if self.white_point is not None:
                self.dlss5.unlock_white_point()
                self.white_point = None
            self.sess.cmd("unpark")
            self._hold_options(False)
            self.sess.cmd("unfreeze")
            if float(self.settings.get("devices_off_m") or 0) > 0:
                self.sess.cmd("devices", "on")
                if self.settings.get("chunk_cut"):
                    self.sess.cmd("chunks", "on")
            self.sess.cmd("hud", 1)
            self._stood = None
            self.frozen = False
        self.subject_hidden = hidden

    def _hold_options(self, held):
        """Engine options set while the world is held (setting hold_options, "Category Key": value) and given back
        to the game's own values when it runs again: Crowd Enabled false keeps the crowd system from recycling its
        people between clip frames (Crowd)."""
        if held:
            self._hold_was = getattr(self, "_hold_was", None) or {}
            self.hold_options = {}
            for name, value in (self.settings.get("hold_options") or {}).items():
                cat, key = name.split(" ", 1)
                if name not in self._hold_was:
                    self._hold_was[name] = self.sess.cmd("option", "get %s %s" % (cat, key)).get("option")
                if isinstance(value, bool):
                    value = "true" if value else "false"
                self.hold_options[name] = self.sess.cmd("option", "set %s %s %s" % (cat, key, value)).get("option")
        else:
            for name, was in (getattr(self, "_hold_was", None) or {}).items():
                if was is not None:
                    cat, key = name.split(" ", 1)
                    self.sess.cmd("option", "set %s %s %s" % (cat, key, was))
            self._hold_was = {}

    def _park(self):
        self.sess.cmd("park", "%.3f" % float(self.settings.get("park_depth") or 12.0))
        self.sess.cmd("anchor")

    def _pose(self, pos, right, fwd, up, vfov):
        vals = [float(v) for v in list(np.asarray(pos, float) - self._pose_fix) + list(right) + list(fwd) + list(up)] + [float(vfov)]
        vals[-1] = float(self.settings["render_vfov"])   # the camera stays wide; _finish cuts the shot out
        self.sess.cmd("pose", " ".join("%.7f" % v for v in vals))
        new = (np.asarray(pos, float), np.asarray(right, float), np.asarray(fwd, float), np.asarray(up, float), float(vfov))
        if self._pose_asked is not None and self._jumped is False:
            # a camera far from the one before: the path tracer's light near it takes longer to settle (capture)
            old = self._pose_asked
            cosang = float(np.clip(np.dot(old[2], new[2]) / (np.linalg.norm(old[2]) * np.linalg.norm(new[2])), -1.0, 1.0))
            self._jumped = bool(np.linalg.norm(new[0] - old[0]) > float(self.settings.get("far_m") or 0.5)
                                or math.degrees(math.acos(cosang)) > float(self.settings.get("far_deg") or 15.0))
        elif self._pose_asked is None:
            self._jumped = True
        self._pose_asked = new

    def view(self, pos, fwd, up, vfov_deg, path):
        """One picture from a pose. The world is held for it (see the module notes) unless the
        subject is already hidden, and let go again afterwards."""
        was_hidden = self.subject_hidden
        if not was_hidden:
            self.settings["render_vfov"] = float(vfov_deg)   # the world runs: the preview's own
            self._set_render_fov()
            self.hide_subject(True)
        try:
            right = np.cross(np.asarray(fwd, float), np.asarray(up, float))
            self._pose(pos, right, fwd, up, vfov_deg)
            r = self.sess.cmd("shoot", int(self.settings["first_settle"]), "view", timeout=120)
            self._finish(self._file(r["file"]), path, vfov_deg)
        finally:
            if not was_hidden:
                self.hide_subject(False)

    # --- frozen capture ----------------------------------------------------------------------
    def begin_frozen(self, first_shot):
        if not self.subject_hidden:
            self.hide_subject(True)
        s = first_shot
        self._last_clip = {}
        self._time_ahead = 0.0
        self._stepped, self._steps_taken = False, 0
        self._shots_taken = 0
        self._pool_clip_on, self._pool_shot_where = False, []
        self._pose(s["pos"], s["right"], s["fwd"], s["up"], s["vfov_deg"])
        st = self.sess.cmd("wait", self.settings["first_settle"], timeout=60)
        self.frozen = True
        if st.get("frozen") != "1" or float(st.get("dilation", 1)) > 1e-5:
            raise AdapterError("the world is not held: time dilation %s" % st.get("dilation"))
        mode = self.settings.get("lock_exposure")
        if mode == "meter" and self.settings.get("hold_clock") and getattr(self, "_meter_shots", None):
            self._meter_exposure(first_shot)
        elif mode:
            self._lock_exposure()
        if self.settings.get("lock_white_point") and os.path.exists(os.path.join(self.dlss5.folder, "OptiScaler.asi")):
            # DLSS 5's automatic white point follows each view like an auto-exposure: hold what it
            # settled on for this first shot (adapters/common/optiscaler_live.py)
            self.white_point = self.dlss5.lock_white_point()
        self._hold_clock(True)

    def _hold_clock(self, hold):
        """The real-time clock, held by our clock plug-in (rtclock in the session) while a take is
        captured, so video ads, holograms and blinking lights stand still with the world. Held
        after the exposure lock: auto-exposure adapts over real time."""
        if hold == self.clock_held or not self.settings.get("hold_clock"):
            return
        mask = self.settings.get("clock_mask")
        r = self.sess.cmd("rtclock", ("hold %.9g" % float(self.settings.get("clock_scale") or 0.0)
                                      + (" %s" % mask if mask else "")) if hold else "run")
        self.clock_held = hold
        self.clock = {k[len("clock_"):]: v for k, v in r.items() if k.startswith("clock_")}
        self._held_since = time.time() if hold else None
        if hold:
            self.sess.cmd("wait", 10)

    def _brightness(self, settle):
        """Mean brightness (0..255) of the rendered frame at the current pose."""
        from PIL import Image
        r = self.sess.cmd("shoot", int(settle), "exposure", timeout=120)
        p = self._file(r["file"])
        with Image.open(p) as img:
            v = float(np.asarray(img.convert("L").resize((320, 180)), dtype=np.float32).mean())
        os.remove(p)
        return v

    METER_LUM = 10.0     # the forced average luminance the views are compared at (the forced range's floor)

    def _meter_exposure(self, first_shot):
        """Auto-exposure settled on the median-bright of the take's metering views, then held by the
        held real-time clock (see Exposure in the module notes): the views compared at one forced
        exposure, the chosen one given first_settle frames of auto-exposure, the camera back at the
        first shot."""
        shots = self._meter_shots
        self.sess.cmd("option", "set Rendering ForcedInstantAutoExposure true")
        self.sess.cmd("option", "set Rendering ForcedExposureAvgLum %.6f" % self.METER_LUM)
        bright = []
        for sh in shots:
            self._pose(sh["pos"], sh["right"], sh["fwd"], sh["up"], sh["vfov_deg"])
            bright.append(self._brightness(12))
        self.sess.cmd("option", "set Rendering ForcedExposureAvgLum -1.0")
        self.sess.cmd("option", "set Rendering ForcedInstantAutoExposure false")
        order = sorted(range(len(bright)), key=lambda i: bright[i])
        pick = order[len(order) // 2]
        sh = shots[pick]
        self._pose(sh["pos"], sh["right"], sh["fwd"], sh["up"], sh["vfov_deg"])
        self.sess.cmd("wait", int(self.settings["first_settle"]), timeout=120)
        auto = self._brightness(1)
        self.exposure = {"mode": "meter", "held_by": "the held real-time clock", "metered_at": self.METER_LUM,
                         "views": [sh2.get("name") for sh2 in shots], "view_brightness": [round(b, 2) for b in bright],
                         "chosen": sh.get("name"), "brightness_auto": round(auto, 2)}
        self._meter_view = sh
        s = first_shot
        self._pose(s["pos"], s["right"], s["fwd"], s["up"], s["vfov_deg"])

    def _lock_exposure(self):
        """Fixes the exposure at what auto-exposure has settled on for the current view: the
        forced average luminance that gives the same frame brightness, by bisection (a larger
        value gives a darker frame)."""
        target = self._brightness(1)
        self.sess.cmd("option", "set Rendering ForcedInstantAutoExposure true")

        # log10 of the forced average luminance. The frame hardly darkens past a value of about 10
        # (Kabuki at noon, one view, 2026-11-23: 161.7 at 1, 66.2 at 10, 64.4 at 100, 61.0 at 1e6,
        # where auto-exposure gave 72; probes/exposure_range.py), so a first shot that auto-exposure
        # made darker than that floor is not reached: the search ends at its upper end and the take
        # is held a little brighter (Kabuki 71.6 for 63.2). A wider range does not help (tried).
        lo, hi = -3.0, 2.0
        got = mid = None
        for _ in range(10):
            mid = (lo + hi) / 2
            self.sess.cmd("option", "set Rendering ForcedExposureAvgLum %.6f" % (10 ** mid))
            got = self._brightness(12)
            if abs(got - target) < 0.004 * max(target, 1.0):
                break
            if got > target:
                lo = mid
            else:
                hi = mid
        self.exposure = {"forced_avg_lum": round(10 ** mid, 6), "brightness_auto": round(target, 2),
                         "brightness_locked": round(got, 2)}
        self.sess.cmd("wait", int(self.settings["settle"]), timeout=120)

    def _unlock_exposure(self):
        if self.exposure and self.exposure.get("mode") == "meter":
            self.exposure = None        # nothing forced: auto-exposure runs again with the clock
        elif self.exposure:
            self.sess.cmd("option", "set Rendering ForcedExposureAvgLum -1.0")
            self.sess.cmd("option", "set Rendering ForcedInstantAutoExposure false")
            self.exposure = None

    def set_camera(self, shot):
        self._pose(shot["pos"], shot["right"], shot["fwd"], shot["up"], shot["vfov_deg"])
        self._shot_since_pose = False
        self._clip_shot = shot.get("kind") not in FROZEN_KINDS
        name = str(shot.get("name") or "")
        self._cam_key = name.split("_", 1)[1] if name[:1] == "t" and "_" in name else None
        if self._steps_taken and self._clip_shot and self.settings.get("step_settle"):
            # a clip's camera after time steps: settle_far whatever camera came before it (Settle: the shot
            # order of a clip frame changes, so a near or far predecessor would change its light)
            self._jumped = True

    def _file(self, rel):
        return os.path.join(self.exchange, *rel.split("/"))

    def capture(self, path, settle):
        self._shot_since_pose = True
        self._shots_taken = getattr(self, "_shots_taken", 0) + 1
        settle = int(settle or self.settings["settle"])
        if self._stepped and int(self.settings.get("step_settle") or 0) > 0:
            # the light after a time step settles at the view the step was taken at before any shot, so the
            # first shot of a clip frame starts from the same settled light as the others (Settle)
            asked = self._pose_asked
            sh = self._step_view()
            if sh is not None:
                self._pose(sh["pos"], sh["right"], sh["fwd"], sh["up"], sh["vfov_deg"])
            spin = float(self.settings.get("step_spin_deg") or 0)
            if spin > 0:
                # the camera turns round at the step view through the settle too: nothing of the scene stays behind
                # the view for the hundreds of held frames after a step (Mid-clip changes)
                self.sess.cmd("spinwait", "%d %.4f" % (int(self.settings["step_settle"]), spin),
                              timeout=60 + int(self.settings["step_settle"]) / 5.0)
            else:
                self.sess.cmd("wait", int(self.settings["step_settle"]), timeout=60 + int(self.settings["step_settle"]) / 5.0)
            if sh is not None:
                self._pose(*asked)
            self._jumped = True
        self._stepped = False
        if self._clip_shot and int(self.settings.get("neutral_frames") or 0) > 0:
            # What the camera rendered before a cut stays in the picture long after it (QC round 9, cyberpunk-014:
            # the moving camera's frame after camera 16 and after its neighbouring pose differed by 1.135 levels
            # of 255 against 0.453 between repeats, 420 frames on). A short look straight up from the shot's own
            # position before every clip shot gives every shot the same predecessor, whatever the shot order
            asked = self._pose_asked
            self._pose(asked[0], np.array([-1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0]), np.array([0.0, 1.0, 0.0]), asked[4])
            self.sess.cmd("wait", int(self.settings["neutral_frames"]), timeout=60 + int(self.settings["neutral_frames"]) / 5.0)
            self._pose(*asked)
            self._jumped = True
        far = bool(self._jumped)
        if far:
            settle = max(settle, int(self.settings.get("settle_far") or 0))
        self._jumped = False
        shot_cut = self._pool_shot_check()
        r, scale, rendered = self._shoot_to(path, settle)
        recheck = self._recheck(path)
        self.last_size = [int(v) for v in self.settings["output_size"]]
        info = {"width": self.last_size[0], "height": self.last_size[1], "rendered_size": rendered,
                "crop_scale": round(scale, 6), "settle_frames": settle, "health": {"problems": self._problems(r)}}
        if recheck:
            info["glitch_recheck"] = recheck
        if shot_cut:
            info["pool_shot_cut"] = shot_cut
        for k in ("rendered_pos", "rendered_fwd", "rendered_up", "rendered_fov", "sim_time", "player"):
            if k in r:
                info[k] = r[k]
        return info

    def _pool_shot_check(self):
        """pool_clip "cut", in the clip (after its first step): right before a shot's settle frames, crowd characters that
        jumped and people new within pool_clip_new_m since the last check are taken out, so someone the crowd system puts
        in view as the camera moves is not in the picture (QC round 20, cyberpunk-111). Returns where each was, or []."""
        if not getattr(self, "_pool_clip_on", False) or str(self.settings.get("pool_clip") or "") != "cut":
            return []
        r = self.sess.cmd("pool_cut", "%.1f %.3f clip %.1f" % (float(self.settings.get("devices_off_m") or 60.0),
                                                              float(self.settings.get("pool_cut_m") or 0),
                                                              float(self.settings.get("pool_clip_new_m") or 0)), timeout=60)
        where = [w for w in str(r.get("pool_where") or "").split(";") if w]
        self._pool_shot_where = getattr(self, "_pool_shot_where", []) + where
        return where

    def _shoot_to(self, path, settle):
        """A shot after `settle` frames (accumulate frames averaged), cut to the asked field of view and written to
        path. Returns (the session's answer, crop scale, rendered size)."""
        r = self.sess.cmd("shoot", settle, "shot", timeout=180)
        more = []
        for i in range(max(1, int(self.settings.get("accumulate") or 1)) - 1):
            x = self.sess.cmd("shoot", int(self.settings.get("accumulate_gap") or 4), "shot%d" % (i + 2), timeout=120)
            more.append(self._file(x["file"]))
        if more:
            self._average(self._file(r["file"]), more)
        scale, rendered = self._finish(self._file(r["file"]), path, self._pose_asked[4])
        return r, scale, rendered

    GLITCH_JUMP, GLITCH_BLOCKS = 24.0, 12   # levels of 255 at 480x270; 6x6 blocks with 15% of their pixels over it

    def _glitch_blocks(self, a, b):
        """6x6 blocks (of 480x270 pictures) where a differs from b by over GLITCH_JUMP in 15% of the pixels. The gas
        station's drop-out is not darker on the whole (the desert behind shows: 132 against 125 levels), so nothing
        here tells it from a person moving close by (Badlands' smoker: 12-56 blocks between clip frames)."""
        d = np.abs(a - b).mean(axis=2) > self.GLITCH_JUMP
        h, w = d.shape
        return int((d[: h - h % 6, : w - w % 6].reshape(h // 6, 6, w // 6, 6).mean(axis=(1, 3)) > 0.15).sum())

    def _recheck(self, path):
        """A fixed clip camera (the same pose as at its last clip frame) whose shot differs from that clip frame in
        GLITCH_BLOCKS or more blocks is shot again in the same held instant after glitch_recheck frames, and the shot
        closer to the last clip frame is kept (QC round 10, cyberpunk-071: Badlands' gas station canopy and front were
        a black block in camera 16 for one clip frame, in round 10 at clip frame 8 and in a replay at 4). A real change
        (a walker close by) shows in both shots alike, so it is kept either way. Returns what it did, or None."""
        n = int(self.settings.get("glitch_recheck") or 0)
        key = getattr(self, "_cam_key", None)
        if n <= 0 or not self._clip_shot or key is None:
            return None
        from PIL import Image
        pos, fwd = self._pose_asked[0], self._pose_asked[2]

        region = self.settings.get("glitch_region")

        def small(p):
            with Image.open(p) as img:
                a = np.asarray(img.convert("RGB").resize((480, 270), Image.BOX), dtype=np.float32)
            if region:
                x, y, w, h = (float(v) for v in region)
                a = a[int(y * 270): int((y + h) * 270), int(x * 480): int((x + w) * 480)]
            return a
        cur = small(path)
        prev = self._last_clip.get(key)
        self._last_clip[key] = {"pos": pos, "fwd": fwd, "img": cur}
        if prev is None or np.linalg.norm(prev["pos"] - pos) > 0.001 or float(np.dot(prev["fwd"], fwd)) < 0.99999:
            return None
        first = self._glitch_blocks(cur, prev["img"])
        if first < self.GLITCH_BLOCKS:
            return None
        again = path + ".again.bmp"
        self._shoot_to(again, n)
        alt = small(again)
        second = self._glitch_blocks(alt, prev["img"])
        out = {"blocks_first": first, "blocks_again": second, "frames": n,
               "between": self._glitch_blocks(cur, alt)}
        run = int(self.settings.get("glitch_clock_frames") or 0)
        if second >= self.GLITCH_BLOCKS and out["between"] < self.GLITCH_BLOCKS and run > 0 and self.clock_held:
            # the same after n more frames: the gas station's black block stayed 420 frames (Badlands replay, clip
            # frame 7, 2026-12-05) and was gone at the next clip frame, after a step. So the real-time clock runs
            # `run` frames with the world held (what streams on it catches up), is held again, and the instant shot
            # once more; the clock's lead is taken off the next steps (clock_carry)
            t0 = time.time()
            if self._held_since is not None:
                self._clock_extra += float(self.settings["clock_scale"]) * (t0 - self._held_since)
            asked = self._pose_asked
            sh = getattr(self, "_meter_view", None)
            if sh is not None:
                # auto-exposure runs with the clock: it sees the view it was metered at, as during a step
                self._pose(sh["pos"], sh["right"], sh["fwd"], sh["up"], sh["vfov_deg"])
            self._hold_clock(False)
            self.sess.cmd("wait", run, timeout=60 + run / 5.0)
            self._hold_clock(True)
            self._clock_extra += time.time() - t0
            self._pose(*asked)
            third = path + ".third.bmp"
            self._shoot_to(third, n)
            alt3 = small(third)
            blocks3 = self._glitch_blocks(alt3, prev["img"])
            out.update({"clock_run_frames": run, "clock_run_s": round(time.time() - t0, 2), "blocks_third": blocks3})
            if blocks3 < min(first, second):
                os.replace(third, path)
                if os.path.exists(again):
                    os.remove(again)
                self._last_clip[key]["img"] = alt3
                out["kept"] = "third"
                return out
            os.remove(third)
        if second < first:
            os.replace(again, path)
            self._last_clip[key]["img"] = alt
            out["kept"] = "again"
        else:
            os.remove(again)
            out["kept"] = "first"
        return out

    def _average(self, first, more):
        """Replaces the frame `first` with the average of it and the frames in `more` (removed)."""
        from PIL import Image
        acc = np.asarray(Image.open(first).convert("RGB"), dtype=np.float32)
        for p in more:
            acc += np.asarray(Image.open(p).convert("RGB"), dtype=np.float32)
            os.remove(p)
        Image.fromarray(np.clip(acc / (len(more) + 1) + 0.5, 0, 255).astype(np.uint8)).save(first, format="BMP")

    def _step_view(self):
        """The view time steps are taken at: the metered view, or the shot named by the setting step_view (probing)."""
        name = self.settings.get("step_view")
        if name and name in (getattr(self, "_shots_by_name", None) or {}):
            return self._shots_by_name[name]
        if getattr(self, "_step_cam_shot", None) is not None and getattr(self, "_meter_view", None) is not None:
            return self._step_cam_shot
        return getattr(self, "_meter_view", None)

    def advance(self, seconds):
        """Exactly `seconds` of world time: the world runs at a reduced time dilation, in stages
        ten times slower each as the target comes near, and is held again. The parked player fell
        a little meanwhile, so it is parked again and the camera's anchor measured again."""
        pre_meter = int(self.settings.get("preroll_meter_steps") or 0)
        in_preroll_tail = (pre_meter > 0 and not getattr(self, "_shot_since_pose", False) and not getattr(self, "_shots_taken", 0)
                           and self._steps_taken >= int(getattr(self, "preroll_steps", 0) or 0) - pre_meter)
        if (self.clock_held and getattr(self, "_meter_view", None) is not None
                and (getattr(self, "_shot_since_pose", False) or in_preroll_tail)
                and self.exposure and self.exposure.get("mode") == "meter"):
            # A step runs the real-time clock for its 1/fps, and auto-exposure with it: it would adapt
            # towards whichever shot came last (QC round 6, cyberpunk-014: whole-frame steps of 1-2% at
            # single clip frames at Cherry). So a step between shots shows the view the exposure was
            # metered on. The pre-roll's own views (set without a shot after them) are left as they are.
            sh = self._step_view()
            self._pose(sh["pos"], sh["right"], sh["fwd"], sh["up"], sh["vfov_deg"])
        # What an earlier step ran over (a slow frame at its end: 0.2 ms at Cherry, QC round 9, cyberpunk-062) is
        # taken off this one, so clip frame n stays at n/fps of world time (The Witcher 3 does the same)
        aim = min(max(seconds - self._time_ahead, 0.5 * seconds), 1.5 * seconds)
        # pre-roll steps (no shot taken yet), but its last pool_cut_tail: crowd characters jumping between them go
        pool_m = float(self.settings.get("pool_cut_m") or 0)
        pool_step = (pool_m > 0 and not getattr(self, "_shots_taken", 0) and self.subject_hidden
                     and self._steps_taken < int(getattr(self, "preroll_steps", 0) or 0)
                     - int(self.settings.get("pool_cut_tail") or 0))
        pool_clip = str(self.settings.get("pool_clip") or "") if (pool_m > 0 and getattr(self, "_shots_taken", 0)
                                                                 and self.subject_hidden) else ""
        pool_args = "%.1f %.3f" % (float(self.settings.get("devices_off_m") or 60.0), pool_m)
        clip_new_m = float(self.settings.get("pool_clip_new_m") or 0)
        late = None
        if pool_clip:
            # people new since the last clip step, found after the clip frame's shots: arrived while they were taken
            # (perhaps drawn in some), so only counted; and everyone noted for the check after this step
            late = self.sess.cmd("pool_cut", "%s watch %.1f" % (pool_args, clip_new_m), timeout=60)
        if pool_step and self._steps_taken == 0:
            self.pool_cut_total = 0
            self.pool_cut_where = []
            self.sess.cmd("pool_cut", "%.1f %.3f snap" % (float(self.settings.get("devices_off_m") or 60.0), pool_m),
                          timeout=60)
        if self.clock_held:
            # the clock our plug-in holds drives the game's frame time: slowing it alone, with no
            # time dilation, moves the simulation and everything on that clock (screens, foliage)
            # by the same step (session command step; see Time steps above)
            share, crept = 1.0, 0.0
            if self.settings.get("clock_carry") and self._held_since is not None:
                # the held clock crept at clock_scale since the last step (or the hold): screens and
                # holograms ran that much ahead, so this step moves the clock that much less (QC cyberpunk-064)
                crept = float(self.settings["clock_scale"]) * (time.time() - self._held_since) + self._clock_extra
                share = max(0.25, (aim - crept) / aim)
            spin = float(self.settings.get("step_spin_deg") or 0)
            r = self.sess.cmd("step", "%.9f %.9g 0.000002 %.6f %.4f" % (aim, float(self.settings["clock_scale"]), share, spin),
                              timeout=300)
            if spin > 0 and self._pose_asked is not None:
                # the camera turned round during the step: back to the view the step was asked at
                p_, r_, f_, u_, v_ = self._pose_asked
                self._pose(p_, r_, f_, u_, v_)
            self._held_since = time.time()
            # what the clock ran ahead and this step could not take off (share at least 0.25) waits for the next
            self._clock_extra = max(0.0, crept - aim * (1 - share)) if share < 1.0 or crept else 0.0
            self.last_clock_share = share
        else:
            r = self.sess.cmd("advance", "%.9f %.6f" % (aim, float(self.settings["step_dilation"])), timeout=300)
        if self.subject_hidden:
            self._park()
            if self.settings.get("census_each_step") and float(self.settings.get("census_m") or 0) > 0:
                # the parked player moved to eight sides and back after every step, the world held: what the game
                # draws is re-evaluated at every clip frame (see census_each_step in the settings)
                self.sess.cmd("census", "%.1f" % float(self.settings["census_m"]), timeout=60)
                self._park()
        if pool_step:
            # crowd characters that jumped in this pre-roll step: out of the world before clip frame 1 (pool_cut_m)
            pr = self.sess.cmd("pool_cut", "%.1f %.3f" % (float(self.settings.get("devices_off_m") or 60.0), pool_m),
                               timeout=60)
            self.pool_cut_total = getattr(self, "pool_cut_total", 0) + int(pr.get("pool_cut", 0))
            self.pool_seen = int(pr.get("pool_seen", -1))
            # where each one was when taken out: x,y,z,jump metres,appearance (QC round 19's request)
            self.pool_cut_where = getattr(self, "pool_cut_where", []) + [
                w for w in str(pr.get("pool_where") or "").split(";") if w]
        clip_cut = None
        if pool_clip:
            # right after the clip step, before any shot: jumpers and newcomers out (pool_clip "cut") or counted
            clip_cut = self.sess.cmd("pool_cut", "%s %s %.1f" % (pool_args, "clip" if pool_clip == "cut" else "watch",
                                                               clip_new_m), timeout=60)
        got = float(r["advanced_s"])
        self._time_ahead += got - seconds
        self._stepped = True
        self._steps_taken += 1
        out = {"advanced_s": got, "ticks": int(r["frames"]), "sim_time": float(r["sim_time"]), "aim_s": round(aim, 9)}
        if self.clock_held:
            out["clock_share"] = round(self.last_clock_share, 4)
        if "devices_reoff" in r:
            # switched-off devices found on again after the step and switched off again (cyberpunk-071)
            out["devices_reoff"] = int(r["devices_reoff"])
        if getattr(self, "_shots_taken", 0) and getattr(self, "pool_cut_total", None) is not None:
            # the first step after a shot (clip frame 2's) says how many the pre-roll took out (steps.jsonl)
            out["pool_cut"] = self.pool_cut_total
            out["pool_seen"] = getattr(self, "pool_seen", -1)
            if getattr(self, "pool_cut_where", None):
                out["pool_cut_where"] = self.pool_cut_where
            self.pool_cut_total = None
        if pool_clip:
            self._pool_clip_on = True
        if late is not None and clip_cut is not None:
            # what the checks before the last clip frame's shots took out (_pool_shot_check)
            if getattr(self, "_pool_shot_where", None):
                out["pool_shot_cut"] = len(self._pool_shot_where)
                out["pool_shot_where"] = self._pool_shot_where
            self._pool_shot_where = []
            out["pool_late"] = int(late.get("pool_late", 0))
            if late.get("pool_late_where"):
                out["pool_late_where"] = [w for w in str(late["pool_late_where"]).split(";") if w]
            out["pool_step_cut"] = int(clip_cut.get("pool_cut", 0))
            out["pool_step_new"] = int(clip_cut.get("pool_new", 0)) + (int(clip_cut.get("pool_late", 0)) if pool_clip != "cut" else 0)
            where = [w for w in (str(clip_cut.get("pool_where") or "").split(";") + str(clip_cut.get("pool_late_where") or "").split(";")) if w]
            if where:
                out["pool_step_where"] = where
        if abs(got - aim) > 2e-5 and r.get("trace"):
            # a step off its aim by more than 20 us (QC round 11, cyberpunk-073: Badlands' step into clip frame 22
            # took 15 frames, not about 100, and ran 0.29 ms over): its last frames (simulation ms / real frame ms /
            # clock scale) go into steps.jsonl, so the frame that overshot can be seen
            out["trace_tail"] = " ".join(str(r["trace"]).split()[-24:])
        return out

    def instant(self):
        """The simulation clock, to 0.1 ms: it stands still while the world is held."""
        return round(float(self.sess.cmd("state")["sim_time"]), 4)

    def wait_frames(self, n):
        self.sess.cmd("wait", int(n), timeout=30 + int(n) / 20.0)

    def screen_grab(self):
        """The window as it is on screen, cut to the field of view of the last shot or view, so
        it shows what that frame shows."""
        img = window.grab(self.hwnd) if self.hwnd else None
        if img is not None and self._last_scale:
            w, h = img.size
            s = self._last_scale
            img = img.crop((int(w * (1 - s) / 2), int(h * (1 - s) / 2), int(w * (1 + s) / 2), int(h * (1 + s) / 2)))
        return img

    KEYS = {"F13": (0x7C, 0x64), "F14": (0x7D, 0x65), "F15": (0x7E, 0x66), "F16": (0x7F, 0x67)}

    def press_key(self, key):
        vk, scan = self.KEYS[key]
        if not window.press_vk(self.hwnd, vk, scan):
            raise AdapterError("the game window is not in front; %s not sent" % key)

    def _pose_error(self, st):
        """(metres, degrees) between the pose asked for and the one the engine rendered, or None."""
        if not self._pose_asked or "rendered_pos" not in st:
            return None
        pos, _, fwd, _, _ = self._pose_asked
        d = float(np.linalg.norm(np.array(redlua.vec(st["rendered_pos"])) - pos))
        f = np.array(redlua.vec(st["rendered_fwd"]))
        cosang = float(np.clip(f @ fwd / (np.linalg.norm(f) * np.linalg.norm(fwd)), -1.0, 1.0))
        return d, math.degrees(math.acos(cosang))

    def _problems(self, st):
        problems = []
        if self.hwnd and not window.is_foreground(self.hwnd):
            problems.append("game window lost focus")
        if st.get("paused") == "1" or st.get("menu") == "1":
            problems.append("game paused (a menu is open)")
        if self.frozen and (st.get("frozen") != "1" or float(st.get("dilation", 1)) > 1e-5):
            problems.append("world not frozen")
        if self.subject_hidden and (st.get("parked") != "1" or st.get("hud_hidden") != "1"):
            problems.append("player or HUD visible")
        if self.clock_held and st.get("rtclock_held") != "1":
            problems.append("real-time clock not held")
        err = self._pose_error(st)
        if err and (err[0] > float(self.settings["pose_tolerance_m"]) or err[1] > 0.05):
            problems.append("camera %.1f mm and %.3f degrees off its pose" % (err[0] * 1000, err[1]))
        if "rendered_fov" in st and abs(float(st["rendered_fov"]) - float(self.settings["render_vfov"])) > 1e-3:
            problems.append("field of view %s, not %s" % (st["rendered_fov"], self.settings["render_vfov"]))
        return problems

    def health(self):
        return {"problems": self._problems(self.sess.cmd("state"))}

    def recover(self):
        """Refocus the window, close a pause, park and anchor again, set the pose again; the held
        world is not let go."""
        # a camera that rendered off its pose by a steady offset (Northside docks, 2026-11-22: 8.7 mm
        # on every try, the player parked under water) is asked that much the other way next time
        last = self.sess.state or {}
        if self._pose_asked and "rendered_pos" in last:
            err = np.array(redlua.vec(last["rendered_pos"])) - self._pose_asked[0]
            if np.linalg.norm(err) > float(self.settings["pose_tolerance_m"]):
                self._pose_fix = self._pose_fix + err
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.hwnd and not window.is_foreground(self.hwnd):
                window.focus(self.hwnd)
            st = self.sess.state or {}
            if st.get("paused") == "1" or st.get("menu") == "1":
                window.press(self.hwnd, "Esc")   # a menu opened (the window lost focus, a key)
                time.sleep(1.5)
            if self.subject_hidden:
                self.sess.cmd("hud", 0)
                self._park()
            if self._pose_asked:
                self._pose(*self._pose_asked)
            if not self._problems(self.sess.cmd("wait", 10)):
                self.sess.cmd("wait", self.settings["settle"])
                return True
            time.sleep(0.5)
        return False

    # --- the scene ------------------------------------------------------------------------------
    def raycast(self, starts, ends):
        """Line probes against built things and open land (not characters or vehicles).
        Returns (hit bool N, points N x 3, normals N x 3)."""
        starts, ends = np.asarray(starts, float), np.asarray(ends, float)
        inp, outp = os.path.join(self.exchange, "rays_in.txt"), os.path.join(self.exchange, "rays_out.txt")
        with open(inp, "w", encoding="utf-8", newline="\n") as f:
            for s, e in zip(starts, ends):
                f.write("%.3f %.3f %.3f %.3f %.3f %.3f\n" % (s[0], s[1], s[2], e[0], e[1], e[2]))
        self.sess.cmd("raycast", timeout=120 + len(starts) / 500.0)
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
        """Characters and vehicles within radius, as oriented boxes of stock sizes around each
        entity's position and axes (capture/obstacles.py); quest characters count as owned."""
        st = self.sess.cmd("obstacles", "%.3f %.3f %.3f %.3f" % (center[0], center[1], center[2], radius), timeout=60)
        out = []
        for n in range(1, int(st.get("obstacle_count", 0)) + 1):
            kind, owned, c, r, f, u, half = st["o%d" % n].split("|")
            v = lambda s: [float(x) for x in s.split()]  # noqa: E731
            out.append({"id": n, "kind": kind, "owned": owned == "1", "center": v(c), "axes": [v(r), v(f), v(u)],
                        "half": v(half), "approx": "stock size"})
        # the targeting system's search lists the people seated in vehicles too (drivers at 10-12 m/s at the
        # Cherry Blossom Market, 2026-12-04); the vehicle's box covers them, so they are left out
        cars = [o for o in out if o["kind"] == "vehicle"]

        def seated(o):
            for car in cars:
                d = np.asarray(o["center"]) - np.asarray(car["center"])
                if all(abs(float(np.dot(d, ax))) <= h for ax, h in zip(car["axes"], car["half"])):
                    return True
            return False
        return [o for o in out if o["kind"] != "human" or not seated(o)]

    def remove_obstacles(self, ids):
        if not ids:
            return {"removed": 0, "skipped": []}
        r = self.sess.cmd("remove", " ".join(str(i) for i in ids))
        return {"removed": int(r.get("removed", 0)), "skipped": [int(v) for v in r.get("skipped", "").split(",") if v]}

    def end_frozen(self):
        """The take is over; the world stays held until the subject is shown again."""
        if not self.subject_hidden and self.frozen:
            self._hold_clock(False)
            self.sess.cmd("unfreeze")
            self.frozen = False
