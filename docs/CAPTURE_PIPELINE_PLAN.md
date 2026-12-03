# Plan: the capture pipeline (pool, scouts, workers, quotas) and capture QC

Status: plan, revised 2026-12-03 with Nathan's decisions; not built. Nathan's request: one command
starts a host on an 8-GPU node whose slots run game instances (some scouts, the rest workers); a
scout runs a Sonnet agent that walks a game and finds locations; workers teleport to each location
and capture it with the chosen rigs; a pipeline is queued per game with a capture quota (flags or a
file), optionally from a locations file whose entries count first (and which the scouts see, to
avoid duplicates); once every quota is met the scout slots become workers until the queue is empty;
each game's captures are pinned to a QC round and reviewed in capture QC (BACKLOG, "Capture QC").

## Decisions (Nathan, 2026-12-03)

| question | decision |
|---|---|
| Steam-account games (RDR2, GTA V, KCD, Death Stranding) in parallel | one at a time across the pool; the code supports parallel instances, tested with Cyberpunk and The Witcher 3 (started from their exes, no Steam client) |
| the node | one whole 8-GPU job, time limit 1 day, kept by process-host |
| slots | default 6 workers + 2 scouts, changeable by flags or the plan file |
| scouted locations | captured at once, after a lenient pre-review |
| what a good location is, in order | 1. people in view; 2. dynamic things (traffic, crowds, water, foliage in wind, animals); 3. close to real life (favour the game's least characteristic areas: in Cyberpunk and Death Stranding the plainer streets, not the sci-fi or "death stranding" set pieces); 4. diversity, the farther from the other locations the better (least important) |
| cost and storage | no cap for now |
| pre-review | a Sonnet look at the location before capture, lenient: it rejects only an obvious, significant problem it is most sure of (confidence 3 in the QC categories). A rejected location is demoted to a second file (reviewable on the site, promotable back), does not count toward the quota, and the scout finds another. A bad capture is tolerable: post-capture QC catches it |
| post-capture QC | capture QC as in BACKLOG (below) |
| rigs | multirig-2k (MyProjectSynthetic `.claude/skills/multirig-2k`): the latest multirig cameras with ST-DM at 2K |
| RDR2 | Reality Redemption 2 neutral in captures (done, 6900911: `install --rr2 neutral`, the default) |

## What exists and what it already gives

- `capture/queue.py` (folder queue: claim, lease, requeue_stale; shareable), `capture/worker.py`
  (`worker --game G [--once]`: restarts a dead game, retakes, packaging, provider QC),
  `capture/runner.py` (the take loop: obstacles, pre-roll, steps, per-shot checks, npc_tracks),
  `capture submit ... --qc-round N` (pins a job and its take to a round).
- `capture/scout.py` + `capture/locations.py` (a location with four previews and a sheet; warn within
  25 m, refuse within 5 m), per-game scouting helpers (fast travel, named places, `--at`), RDR2's
  in-game overlay (`publish_locations`).
- `capture/qc.py` / `qc_site.py` / `qc_sandbox.py`: rounds, ledgers, the sandboxed Sonnet reviewers
  under `qc watch`, the site (with an empty Captures place per game), PROMPTS per kind of review,
  `tools/qc_round.py` tagging `qc/<game>/round-NN`; takes record `<commit>+changes`.
- process-host: one host job per state directory, its own job shape from a config, runs restarted
  near the time limit (exit 143 = resume).
- `rigs/camrigs.py`: the camera-rig repository's ST-DM solved per location with a stand-in subject box.
- An rtxp6000 node: 8 GPUs, 128 CPUs (Wine uses those numbered below 64: 8 cores per instance).

## Rigs: multirig-2k for a game location

multirig-2k's cameras come in two kinds:

- **The ST-DM family**, which needs only a region to enclose (our stand-in subject box, as now):
  near and far rings; per ring 32 temporal views and an input view over the 58-frame window; 31
  freecam views (the ring-32 freecam that replaces the random temporal views); the space-time 56
  view; 345-pose sweeps (near and near-wide at t0, t51 and a random t >= 40; far at t0); the other
  elevation sweep and the inside-out sweep per ring; the Diverse trajectory (345 poses). Landscape
  2560x1440; portrait 1440x2560 crops the same cameras.
- **The performer rigs**: full-body orbit / v7d / r9h / rig_next body and face rings, the face
  following view and face ring 8. They orbit and track a performer's skeleton (SMPL-X pelvis, head),
  which a game location does not have.

The geometry is `rendering/multirig_math.py` in MyProjectSynthetic (numpy only, 1,276 lines at
20189f849), read from that repository's git objects at a pinned commit (no download, no copy):
a new provider `rigs/multirig.py` (`--provider multirig`), like `rigs/camrigs.py`, with the scene's
raycasts filling multirig_math's room grid. The camera-rig repository we use today (camrigs at
5ebf07d) has the older ST-DM only (1344x768, no ultra groups).

What one location costs, ST-DM family, landscape renders (portrait cropped): near ring about 6,500
shots (32 temporal + input + 31 freecam over 58 frames, space-time 56, six 345 sweeps, other
elevation, inside-out), far ring about 4,800, the trajectory 345: **about 11,700 shots**. At the
seconds per shot measured in this week's takes:

| game | s / shot | one location |
|---|---|---|
| RDR2 | 0.8-1.0 | about 3 h |
| GTA V Enhanced | 1.9 | about 6 h |
| The Witcher 3 | about 3 (to measure) | about 10 h |
| Kingdom Come | 5 | about 16 h |
| Cyberpunk 2077 (path traced, 8 frames averaged) | 10-14 | about 40 h |

So a quota of 10 Cyberpunk locations is about 400 GPU-hours; the scope per game is decision R3.

## The pieces

1. **Instances** (`capture/host/instances.py`): instance k of a game = its own display, its own prefix
   (a copy of the game's), its own game folder as a hard-link farm of the installed one (`cp -al`,
   almost no space) with the folders our installs write made real copies (mod folder, exchange
   folder, settings), its own exchange folder, its own GPU. The adapters already take paths from
   functions (`host.prefix(game)`, the exchange folders, `host.use_display`), so an instance is one
   environment variable (`CAPTURE_INSTANCE=k`) those functions read. Built for any game; the
   Steam-account games are limited to one running instance by the pool's lock (decision).
2. **Pool host**: `capture pool start [--workers 6 --scouts 2] [--file pool.yaml]` starts a
   process-host instance in its own state directory (`out/pool/ph`) holding one whole 8-GPU job for 1
   day (successor queued by process-host near the limit). Its one run, `capture pool serve`, owns
   the slots: each slot is a child in its own `srun --exact --gres=gpu:1` step, a worker (`capture
   worker --game G --instance k`) or a scout (`capture scout-agent --game G --instance k`). It
   re-reads the plan every poll and records slots in `out/pool/state.json`; after a restart it
   rebuilds them from the plan and the queue (stale leases requeue). `capture pool status`; a
   Pipeline tab on the QC site later.
3. **Plan**: `capture pool queue --game cyberpunk=10 --game witcher3=10 [--locations file]
   [--rigs multirig] [--workers N --scouts N]` or `--file plan.yaml` (games, quotas, rigs, clock and
   weather per game, slots). Per game it (a) pins a round: refuses a dirty tree, tags HEAD as the
   game's next round `qc/<game>/round-NN` and records it in the plan (the round's evidence will be
   these captures); (b) queues `submit --qc-round N` jobs for the locations file's entries of that
   game, up to the quota; (c) leaves `remaining = quota - queued` for its scouts. A quota counts
   locations (each with all of the plan's rigs). Locations in the file count first; the scouts get
   every saved location as their duplicate reference.
4. **Slot policy**: scouts go to games with `remaining > 0` (most remaining first; a Steam-account
   game only while the Steam lock is free), every other slot is a worker on the game with the most
   pending jobs it may run. When every `remaining` is 0 the scout slots become workers; when the queue
   is empty and every quota is met, the pool stops its run (process-host lets it end).
5. **Scout agent** (`capture scout-agent`): Sonnet through `claude -p` in the QC sandbox, reaching the
   game only through a small tool CLI:
   - `candidates`: points to try (fast-travel points, named places, walkable or road points, plus
     random offsets around them);
   - `look x y z`: teleport and four previews with the world running, plus the people and vehicles
     around (the obstacles listing) so it can count people and moving things;
   - `nearby`: every saved and demoted location of the game, for spacing and duplicates;
   - `fits x y z`: whether the plan's rigs fit there (multirig's near-ring check);
   - `save x y z facing name`: `capture scout --at`, which refuses within 5 m.

   Its prompt (`docs/qc/scout.md`) holds the decision's priorities in order: people, dynamic things,
   real-life plainness, then distance from the other locations. A session runs until its game's
   `remaining` is 0 or N locations, then the pool starts another.
6. **Pre-review** (new kind of review in `qc watch`, `PROMPTS["location"]`, `docs/qc/location_reviewer.md`):
   a Sonnet look at a saved location's previews, sheet, people list and fit, in the QC categories,
   told to be lenient: reject only a confidence-3, significant problem (a HUD or marker in view,
   the rig inside a wall, the player visible, a sci-fi set piece filling the view). Pass: the
   location's jobs are queued at once and `remaining` drops. Reject: the location moves to
   `out/locations/demoted.json` with the reason; it does not count; the scout goes on. The site lists
   demoted locations per game with their previews and a Promote button (queues it as a pass).
7. **Workers**: `capture worker` as today, plus `--instance k`, the pool's Steam lock, and the
   multirig provider.
8. **Capture QC** (BACKLOG design, built here; post-capture): `captures.json` per pinned round (the
   takes pinned to it, filled as they finish); the round's page shows them as extra evidence; a
   Captures page per game (accept / reject / retake with a reason per take; a per-game captures
   ledger); a Sonnet review per capture (`PROMPTS["capture"]`, `docs/qc/capture_reviewer.md`: the
   cheap tools over the whole take, frames only where they point, a short ranked list of spots for
   Nathan to look at first), queued in `qc watch` beside round reviews; a capture finding can be
   promoted to the game's findings ledger. Reject on the Captures page = requeue (retake) or drop
   (the location is demoted and its quota slot reopens).

## Order of work (each step with its check)

1. Instances (display, prefix copy, hard-link farm, exchange, `CAPTURE_INSTANCE`). Check: two
   Cyberpunk instances and two Witcher 3 instances capturing at once on four GPUs, verify passing on each.
2. The multirig provider (ST-DM family at 2K) with the plan's scope (R1-R3). Check: one location per
   game solved; poses and intrinsics against multirig_math's own tests; a short capture in RDR2.
3. Pool host with fixed slots (workers only), the plan, round pinning. Check: 4 Cyberpunk + 4 Witcher 3
   workers draining a queue on one node; a forced restart resumes it.
4. The Steam lock. Check: an RDR2 worker beside Cyberpunk workers; a second Steam game waits.
5. Scout agent and pre-review. Check: 10 scouted Cyberpunk locations and their pre-reviews, for
   Nathan to look at (demoted ones included).
6. Scouts in the pool, quotas, scouts turning into workers. Check: a small plan end to end.
7. Capture QC (captures.json, Captures page, capture reviews, promotion). Check: the small plan's
   captures reviewed on the site.
8. Docs: README section, docs/QC_LOOP.md (location and capture reviews), docs/POOL.md (operating the
   pool and its runbook for the master session).

## Still to decide

- **R1. Portrait 2K.** A 1440x2560 portrait view needs 2560 rendered pixels top to bottom; our game
  windows are 2560x1440 (landscape), so a crop gives 1440 at most. Options: (a) portrait crops at
  1440 pixels tall, upscaled to 2560 (soft); (b) a portrait window (1440x2560) for the portrait
  cameras, where a game accepts one (to test per game: windowed Cyberpunk and RDR2 likely do; it doubles
  the shots); (c) landscape only for now. Recommended: (c) to start, then (b) where it works.
- **R2. The performer rigs** (body and face rings, face views). Options: (a) skip them in games;
  (b) render them around the stand-in at the spot (an empty orbit: background plates); (c) later,
  a game character as the performer (its bones each frame through the game's natives; a large
  piece of work per game). Recommended: (a) now, (c) as a later project.
- **R3. Scope per location.** The full ST-DM family is about 11,700 shots (3 h in RDR2, 40 h in
  Cyberpunk). Options: the full family everywhere; or per game (for example near ring only, about
  6,500; or temporal + freecam + sweeps at t0 only). Recommended: near and far rings in the fast
  games (RDR2, GTA V), near ring only in Cyberpunk and KCD until the per-shot time comes down.
- **R4. Window length.** multirig's window is 58 clip frames (ultra); our QC clips are 30. The
  pipeline uses 58.
- **R5. Clock and weather per game.** Today every take is at 12:00 with the weather held (RDR2 sunny,
  KCD cloudless_sunny). Keep noon, or draw a time of day and weather per location (more diversity,
  more of the faults that come with them: low sun, moving clouds).
