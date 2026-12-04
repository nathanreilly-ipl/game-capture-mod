# The QC loop: every game's captures reviewed in rounds

Since 2026-12-02 the whole loop runs on CoreWeave (Nathan): captures, reviews, fixes. A game goes
round by round: the master session fixes faults in its captures and builds a round; reviewer agents
go through it for every fault in seven categories; Nathan reviews it on the QC site as he likes; the
master session triages what they found and fixes it; the next round shows whether the fixes held.
Every finding lives in the game's ledger across its rounds, so nothing found is lost between rounds.

Since 2026-12-03 the fixes are made by fixer agents on the QC host (Nathan): one Claude session per GPU,
each on one game at a time in a sandbox with its own clone and its own instance of the game; the
master session reviews what they change outside the game's own folder and merges it ("Fixers").

Before 2026-12-02 the reviews ran on the Windows PC and rounds travelled over S3 (rounds up to RDR2
1, GTA V 3, Cyberpunk 4, The Witcher 3 6, KCD 1); `capture qc import` brought them and their
findings into the ledger (see "History").

## Who does what

- **Nathan:** chooses the games and how many rounds each gets; reviews any round on the QC site
  (agree, disagree or can't tell on each finding, a comment, done to close it, findings of his own);
  his word on what is a fault and what matters is final, but a verdict from a quick look does not
  overrule a reviewer that later finds more evidence (see "The ledger").
- **The master session** (the CoreWeave Claude Code session; under the claude-code process host when
  Nathan runs it there): captures, fixes, commits and pushes; builds rounds; triages every finding
  and every submission of Nathan's; keeps the tools, the prompt and this document right. Its runbook
  is the last section.
- **Reviewer agents:** headless Claude Code (`claude -p`, Sonnet by default), started by the
  reviewer daemon (`capture qc watch`), one per round, at most two at once, each in its own sandbox.
  They read the round's data, run the QC tools on it and write findings; they never touch a game,
  the repository or anything outside their round's `feedback/`.
- **Fixer agents:** headless Claude Code (Opus, medium effort), started by the QC host (`capture qc
  host`), one per GPU, four at most, each fixing one game's reviewed round in a sandbox ("Fixers"). A
  fix confined to `adapters/<game>/` is merged by the host's merge gate; anything else waits for the
  master session.
- **The Windows session:** brings new games to a first working capture (scripts, scouting, an
  initial set of photorealism mods, a clean-slate install), so the Linux port is not a confound
  there. It takes no part in reviews any more.

## The categories

The three aspects (geometry, lighting, NPCs) each split into continuity and accuracy; a seventh
category, plausibility, stands on its own.

| | Continuity (frames over time, and frames of one instant) | Accuracy (each frame against itself and the game) |
|---|---|---|
| **Geometry** (NPC rigs included) | meshes changing shape abruptly, flickering in and out, appearing or disappearing, cloth vibrating, objects flung by physics | floating objects, missing meshes, implausible deformation |
| **Lighting** | exposure changes, shadow, light or texture flicker, lighting changing faster than real light could | incorrect or missing shadows, unlit sources, mislit surfaces, cut-off screen-space reflections, noise, washed-out colours, wrong exposure |
| **NPC** (people, animals, vehicles) | abrupt stops, animation or pathfinding glitches, implausible motion (a cart lifting off) | behaviour with no plausible reason, especially reacting to the hidden player |

**Plausibility** (Nathan, 2026-11-25): anything hyper-specific to the game's world that does not
exist, or is very uncommon, in real life (Death Stranding: chiral growths, beacons into the sky,
holograms, signs). The captures stand in for real footage, so such things are cut where the game
allows (AGENTS.md section 1); reviewers report what is still in view.

The full definitions, word for word as every reviewer gets them, are in `docs/qc/reviewer.md`, the
one place they are kept. In data they are written `geometry_continuity`, `geometry_accuracy`,
`lighting_continuity`, `lighting_accuracy`, `npc_continuity`, `npc_accuracy`, `plausibility`.

## Where everything is

```
out/qc/state.json                     each game's state, round, id counter, reviewer session id
out/qc/<game>/ledger.json             every finding of the game, across rounds (the authority)
out/qc/<game>/round-NN/               a round, as tools/qc_round.py built it
    manifest.json                     game, round, commit, takes, what changed, tools new
    <location>__<stamp>/              one take: logs, raw/ (JPEG), videos/, sheets/, metrics/, evidence/
    feedback/known_findings.json      the open findings the reviewer was asked about (from the ledger)
    feedback/prompt.md                the reviewer's prompt as given
    feedback/findings.json            the reviewer's findings, ids given, carried, problems
    feedback/report.md                the same for reading
    feedback/human_findings.json      Nathan's own findings for this round
    feedback/agent_output*.json, agent_stderr.log, work/   the reviewer's passes and evidence
out/qc/.sandbox/<game>-round-NN/      the reviewer's sandbox home and Claude config (session files)
out/qc_site/events/                   what the master session has to handle (*.json, handled: *.json.done)
out/qc_site/human/<game>/round-NN/    Nathan's submissions as sent (a refused one: *.rejected)
out/qc_site/address.json              where the site runs now (node, port)
out/qc_site/host_logs/<job>.log       the site's and the daemon's output (process-host)
out/qc_out/, out/qc_in/               the rounds and feedback of the Windows era (history; imported)
```

A game is in one state at a time (`capture qc status`): `queued` (its newest round waits for a
reviewer), `reviewing`, `reviewed` (findings in: the master session's turn), `failed` (the reviewer
gave no usable findings: `capture qc enqueue <game> <round> --redo`), `imported` (history only).

## Building a round (master session)

1. Fix, then **commit and push**. The round records HEAD; uncommitted changes are warned about and
   not recorded (a take made with them records `<commit>+changes` in its `take.json`).
2. Retake the game's comparison set (below) with the fix, then:

   ```bash
   uv run --project . python tools/qc_round.py <game> <round> --takes <take> ... \
       --changes "what changed since the last round, with numbers" \
       --tools-new "tools new since the last round" [--reuse <take> ...]
   ```

   It writes `out/qc/<game>/round-NN/`, tags the commit `qc/<game>/round-NN` and pushes the tag,
   and queues the round; the site shows it at once and the daemon reviews it when a slot is free.
   A round that already has findings is never rebuilt: make the next round. `--reuse` marks takes
   sent again unchanged (sweeps that no fix touched); `--no-queue`, `--no-tag` when wanted.
3. Per take it holds: `capture_log.jsonl`, `steps.jsonl`, `shots.json`, `take.json`, `npc_tracks.jsonl`;
   full-resolution frames as JPEG (every camera at every clip frame of a clip; of a near sweep every
   6th pose, the flagged ones and 30 consecutive poses); the preview videos; the sheets;
   `metrics/` (temporal_flicker or sweep_flicker on the full take, npc_tracks with its drawings);
   `evidence/` (qc_evidence: timestamps, strips, difference strips, crops of pops). `known` spots per
   location come from `out/qc/<game>/notes.json` ({location id: [text, ...]}; `--notes` for another
   file): keep them current, a stale one misleads the reviewer (gtave round 4).

**The comparison set:** per game a fixed set of locations, each with a near sweep (345 poses at one
held instant) and a 30-clip-frame clip (`--last-frame 30 --cameras "H_near_moving,H_near_temporal_00,
H_near_temporal_16"`), retaken every round so rounds compare like with like.

## Reviews (the reviewer daemon)

`capture qc watch` runs for good (process-host run `qc-review`). When a game is queued and a slot is
free it:

1. writes `known_findings.json`: every open or unknown finding of the game first seen in an earlier
   round (Nathan's own included), with its history, Nathan's verdict and comment, and the triage
   note;
2. starts the reviewer with `docs/qc/reviewer.md` filled in for the round (`capture qc prompt <game>
   <round>` prints it), in its sandbox, with a fixed Claude session id;
3. when the reviewer stops, reads `findings.json`: if its coverage has gaps (a take missing, "not
   checked", or a thin note: only sheets, strips or metrics, flagged poses or full frames not
   opened) or it left an earlier finding unaccounted for, resumes the same session with what is
   left, up to 6 passes;
4. then runs `capture qc report`: ids, the ledger, `report.md`, and an event for the master session.

A reviewer covers all seven categories over every take: the evidence tool's output, strips of every
camera, full frames at the first, middle and last clip frames and wherever a metric points, ten
sweep poses and the flagged ones, every person followed. Reviews take 30-90 minutes and cost about
$1.5-3.5 each (Sonnet, the Windows era's figures). A reviewer stopped by SIGTERM (process-host
moving the daemon to a new job) is resumed in its session when the daemon starts again; one that
cannot be resumed is reviewed again from the start. One past `timeout_min` (240) is stopped.

Settings (`capture qc config`, in `out/config.json`, section `qc`): `--max-agents` (2), `--model`
(sonnet), `--max-passes` (6), `--sandbox` (auto), `--bwrap` (found), `--claude` (found),
`--agent-cmd` (a stand-in reviewer, tests only). `capture qc run` reviews the queue once and returns
(the daemon is the normal way); `capture qc review <game> <round>` one round now; `capture qc
continue <game> <round>` more passes for a reviewed round.

### The reviewers' sandbox

On Linux every reviewer runs in bubblewrap (`capture/qc_sandbox.py`). Read-only: the system, the
repository, its round's data, uv and its Pythons, the claude program. Writable: its round's
`feedback/`, a private `/tmp`, its own Claude config folder (with the real credentials file bound
in, so a token refresh reaches the real file). Its own user, process, IPC and host-name namespaces:
it cannot read other processes' environments or folders, nor signal them. The network is shared
(the reviewer must reach the API; bubblewrap cannot allow one host only). The nodes have no
system bwrap: the Steam runtime's `srt-bwrap` is used; the container these nodes run in overlays
parts of `/proc`, so the node's `/proc` is bound rather than mounted fresh. Its tools are
`Read, Glob, Grep, Write, Edit, Bash(uv run *)`, with no MCP servers.

`capture qc sandbox-check` proves it on the node it runs on (writes outside `feedback/` refused,
`~/.ssh` hidden, other processes' environment unreadable, `claude -p` answering from inside):
all passed on slurm-rtxp6000-209-091, 2026-12-02. Until 2026-12-04 its process probe read the
environment of `getppid()`, which inside the PID namespace is 0 (the node's init, never ours); it
now probes the checking process itself, outside the sandbox (environment unreadable, no signal: both
held on slurm-rtxp6000-209-083, 2026-12-04). Run it on a new kind of node or after changing the
sandbox.

## Fixers

The QC host (`capture qc host`, capture/qc_fix.py) runs the reviewers as `qc watch` does and, beside
them, fixer slots: each slot a Slurm step of the host's job with one GPU and 8 real cores (Wine uses
CPUs below 64 only). A game goes round this loop, one job at a time (Nathan, 2026-12-03):

1. **Fix job.** A fixer gets the round's report, findings and the game's ledger (Nathan's verdicts
   weigh most) and its prompt (`docs/qc/fixer.md`). It triages every open finding, finds causes with
   probes, fixes, checks each fix with targeted measurements (a probe, `hold_step_check`, a short
   clip), commits on `fix/<game>-round-NN` and writes its hand-off (`handoff.json`: summary, a triage
   line per open finding with numbers, the next round's plan, notes, docs text, questions). It does
   not build the round. Budget 8 hours, then a last turn to commit and hand off; up to two more passes
   of the same session while the hand-off misses a triage line.
2. **Merge gate.** Every changed file under `adapters/<game>/`, nothing left uncommitted, a clean
   rebase onto master, the no-game tests and `tools/check_lua.py` passing: the host fast-forwards
   master in the main repository (only while it is on master, and git refuses where a local change
   would be overwritten), pushes, applies the triage and notes, and queues the round job (event
   `fix_merged`). Anything else: event `fix_ready` for the master session, which approves
   (`capture qc fix approve <job>`: the same gate without the folder rule, or `--merged <sha>` after
   merging by hand) or denies (`capture qc fix deny <job> --note "..."`: the job goes back first in
   line, on its branch, its Claude session resumed with the note).
3. **Round job.** No agent: in the slot's clone at the merge commit, the fixed round's takes again
   (the hand-off's `round_plan`: which to retake, which to send again unchanged, settings, and `extra`:
   takes the fixer captured itself with the fix, found in the job's `out/`), then `tools/qc_round.py`
   builds round N+1; the host pushes its tag and queues it for the reviewers (`fix_round_queued`).
   A take that fails is taken once more before the round job gives up (`fix_round_failed`);
   `capture qc fix round <game>` runs it again in the same job's queue, keeping the takes already
   done there (Cyberpunk round 7, 2026-12-04: one clip failed on the game's first start, after five
   takes and three hours).
4. The reviewers review round N+1; once reviewed, the game can have its next fix job.

**Order:** a free slot takes a round job first, then a denied fix, then the game whose latest review
finished longest ago and still has open findings. A game is held from its fix job until its next
round is reviewed, so no two jobs work on one game and each fix starts from a master holding the
game's earlier fixes. `capture qc fix hold <game>` keeps a game away (the master session working on it
itself), `release` gives it back; `capture qc fix config --set games='["kcd", ...]'` limits the
fixers to some games. Since 2026-12-04 that list is Cyberpunk and The Witcher 3 (both started without
Steam, both proved in the sandbox: started, driven and probed from inside). The Steam games wait: RDR2
started offline from an instance's own game folder quits by itself 40-80 s after its window opens
(after the brightness calibration screen), in the sandbox and outside it alike; GTA V, KCD and Death
Stranding go through the same offline Steam client and are added once RDR2 starts there.

**Where:** each slot keeps a clone, `~/projects/game-capture-mod-fix-<slot>` (`git clone --shared`:
the main repository's objects borrowed read-only, so a fixer cannot move master; its own `.venv`);
the gate has its own, `~/projects/game-capture-mod-gate`. Each game has one fixers' instance
(`capture/host/instances.py`, instance 50; the capture pool uses 1-8), made or brought up to date from
the installed game at each job's start, the job's branch's scripts installed into it
(`install --only scripts`, the instance's own install record). Slot k uses display `:160+k`.
`out/qc/fix/`: `state.json` (each game's stage and each job), `jobs/<id>/` (job.json, prompt.md, the
agent's output and stderr, `handoff/`, the fixer's own `out/`, result.json, the step's log),
`cache/<game>/` (shader caches kept between jobs).

### The fixers' sandbox

Bubblewrap again (`capture/qc_sandbox.py` wrap_fixer), as for reviewers but for a session that runs
a game:

- **writable:** its clone (its branch, its `.venv`), its game's instance (game folder and Proton
  prefix), its job's own `out/` (takes, probes, logs it makes, and the Steam runtime's copy that
  pressure-vessel makes at each game start: `PRESSURE_VESSEL_VARIABLE_DIR`), its hand-off folder,
  its Claude config folder and home, a `/tmp` of its own (node-local, one for all the job's passes);
  the Steam runtime's empty lock file `files/.ref` (pressure-vessel opens it read-write);
- **read-only:** the system and `/sys`; the GPU device nodes (the step's cgroup lets one GPU
  through); `out/host` (Proton, the Steam runtime, Xvfb, the NVIDIA driver; its `logs/` is the job's
  own); `out/config.json`,
  `out/locations`; the round it fixes, the game's ledger and notes, the takes the round was built
  from; the main repository's git objects; the camera-rig repository; uv and its Pythons, the conda
  environment (ffmpeg), the claude install;
- **not there:** the rest of `out/` (other games, other fixers' instances, the capture pool, the QC
  site), the main working copy and its refs, the rest of home (`~/.ssh`, `~/.aws`, git credentials,
  other projects), the Slurm socket;
- **processes:** its own user, IPC and UTS namespaces, but not a PID namespace: the game's Steam
  runtime container nests bubblewrap, which inside a PID namespace looks its child up in the node's
  /proc by a pid that /proc does not know, and hangs (2026-12-04). A Landlock domain
  (`capture/landlock.py`), entered once by the fix job so its passes and the game a pass left
  running share it, does that part instead: no signal to a process outside, no ptrace
  of one (so no `/proc/<pid>/environ` or `root` of one), no abstract Unix socket made outside (another
  fixer's X server). It can list the node's processes and their command lines. What it leaves
  running ends with its Slurm step;
- the network is shared (the API); there are no credentials inside for S3, git pushes or a Steam
  login, and Steam games run their client offline in the instance;
- the `out/` it sees sits at out/'s real path and the repository's `out` link points there, so the
  Proton prefix's symlinks into `out/host` and the instance's rewritten paths resolve as outside.

One gap: an instance's large game files are hard links into the installed game, so a write to one
would change the installed game too. The job's runner compares them before and after
(`fix_touched_installed_game` if one changed). `capture qc fix check --game <g> [--start]`, in a GPU
step, proves the sandbox on a node: what is writable and hidden, the GPU, nested namespaces (Xvfb's
helper, the offline Steam client), an outside process out of reach (signal, environment, root), the
game started and driven in its instance, a Claude answer.

## The ledger

`out/qc/<game>/ledger.json`, one entry per finding id (`<game>-NNN`, from the game's counter, the
same for agents' and Nathan's findings), each with what was found where, its status and its history
(per round: who said what). `capture qc ledger <game>` lists it.

**A finding's life** (Nathan, 2026-12-02):
- **new**: a reviewer reports it; `report` gives it the next id.
- **open, still present**: a later reviewer reports it again with `previous_id`; the id carries on.
- **gone**: a reviewer lists it under `gone`, with why (no longer there, or never a fault). Closed.
- **done**: Nathan marks it done on the site. Closed.
- **unknown**: a reviewer neither reports it again nor lists it as gone (after being sent back for
  it). It is carried forward, and the next reviewer is told to check it first.
- **seen again after closing**: a reviewer that reports a closed id again gets a new id, `same_as`
  the old one, so the history stays and nothing reopens by itself.
- Nathan's **verdicts** (agree, disagree, can't tell, with a comment) and the master session's
  **triage** (fixed, open, not_a_fault, with a note and the fix's commit) are recorded on the entry
  and given to the next reviewer; they do not close a finding. Only `capture qc triage ... --close`
  does, for something by design (the rig's moving camera having no clip frame 1, say), and Nathan's
  done. A reviewer reading "fixed" checks the fix held; reading Nathan's disagree, it weighs it
  against what it sees and says why.

`report` replaces a round's agent outcomes when run again, so it can be run as often as needed. The
ledger is the authority: a round's `findings.json` is what its reviewer wrote (ids added), and a
later verdict or close shows on the site and in the next prompt without rewriting it.

## The QC site

`capture qc site` (process-host run `qc-site`, port 8765): one page with a tab per game, its rounds
on the left (state, finding counts, carried, Nathan's), the round in the middle (what changed,
every take's videos, metrics with blips and flagged steps, a frame viewer per camera, sheets,
evidence, people's tracks and events, the take's record, any other file), and on the right the
agent findings with their ledger status, evidence thumbnails, history, Nathan's controls, the
carried findings, and his own findings. It reads the files as they are on each request: a round
appears when `qc_round.py` writes it, findings when `report` writes them; the page checks every
20 seconds. Nothing is deployed.

- **Reaching it:** `capture qc site --url` prints the node and port, and how to forward them (VS Code
  Ports panel: `<node>:8765`; or `ssh -L 8765:<node>:8765 <login node>`). The node changes when
  process-host moves the run to a new job; the forward must follow.
- **Access:** a token in `~/.config/qc-site/token` (owner only), given once as `?token=...` and kept
  as a cookie. The port is reachable from the cluster's network, hence the token.
- **Submitting:** drafts stay in the browser until "Submit review". A submission is written to
  `out/qc_site/human/<game>/round-NN/<stamp>.json`, taken into the ledger at once (new findings get
  ids), and an event is written for the master session. A refused one is kept as `*.rejected` and
  the page says why.
- **Captures:** each game's tab lists its captures under the rounds (capture QC, below): the
  review's state, its suggestion and Nathan's decision (`*`: the pool has not acted on it yet). A
  capture's page has the preview mosaics, the numbers and maps from the full capture, every camera's
  frames (served as JPEG from the take's raw frames), every camera's video, the sheets, the people's
  tracks and the evidence; on the right the reviewer's ranked spots (each with "show frame" and
  "promote to the game's findings"), the decision (accept, retake, drop, with a reason) and a form
  for a finding of Nathan's own.

## Events

`out/qc_site/events/<stamp>_<kind>_<game>_round-NN.json`, kinds `review_done` (summary, problem
count, carried ids), `review_failed` (why), `human_submit` (the submission's file, new ids, the
note), and from the fixers (`review: "fix"`, with the job): `fix_ready` (waits for the master
session: files, why, summary), `fix_merged` (merged by the gate or approved), `fix_failed` (no
usable hand-off), `fix_nothing` (no commits: triage applied, no round job), `install_changed` (merged
scripts or install steps: the shared install needs `capture install`, ask the capture pool first),
`fix_touched_installed_game`, `fix_round_queued`, `fix_round_failed`, `fix_host_error`; and from
capture QC (`review: "capture"`, `<stamp>_<kind>_<game>_<capture>.json`): `capture_reviewed`
(suggestion, spots, summary), `capture_review_failed` (why), `capture_decided` (Nathan's action and
reason), `capture_promoted` (the new finding's id). `capture qc events` lists those not handled; `capture qc events --done <file> ... [--note]`
marks them handled (a `.done` file beside each). Events stay until marked, so a master session that
restarts picks up where it left off.

## Running it

Three process-host runs (`~/projects/process-host`, `~/.config/process-host/config.toml`), one Slurm
job between them. With fixers the host job needs a GPU per fixer (4 GPUs, about 40 CPUs, 240 GB);
`qc host` replaces `qc watch` (reviewers only: `qc watch`, or `qc host --fixers 0`):

```bash
process-host add qc-site   --cwd ~/projects/game-capture-mod --run-dir ~/projects/game-capture-mod/out/qc_site -- ./capture.sh qc site --port 8765
process-host add qc-host   --cwd ~/projects/game-capture-mod --run-dir ~/projects/game-capture-mod/out/qc_site -- ./capture.sh qc host
process-host add qc-captures --cwd ~/projects/game-capture-mod --run-dir ~/projects/game-capture-mod/out/qc_site -- ./capture.sh qc captures watch
process-host add qc-deliver --cwd ~/projects/game-capture-mod --run-dir ~/projects/game-capture-mod/out/deliver/host -- env CLAUDE_MAIL_SESSION=<the master session's id> ./capture.sh deliver --watch
process-host status        # running, on which job and node (qc-deliver: not now)
```

`qc-deliver` (2026-12-04; removed the same evening, when Nathan withdrew the captures from the hub: do not
add it again until its new destination is set up, README) ships captures to the STDM Data Hub and mails the hub's publisher through
claude-mail; outside Claude Code claude-mail needs a session id, so the run carries the master
session's (`claude-mail whoami`): the publisher's replies then reach the master session. A new master
session adds the run again with its own id. Its output is `out/deliver/host/host_logs/<job>.log`.

Each exits 143 on SIGTERM and starts again in the next host job by itself; the daemons resume the
reviews they were running, and an interrupted fix job resumes its Claude session (what it had running,
a game or a probe, is lost). Their output is `out/qc_site/host_logs/<job>.log`. After changing code a
run uses, restart that run: `process-host remove <run>`, wait for its "ended with exit" line in
`~/.local/state/process-host/logs/host_<job>.out` (a remove acts at the host's next poll, up to 30 s;
an `add` before it leaves the old one running), then `add` it again. `qc-host` for `capture/qc.py`,
`capture/qc_fix.py` or the sandbox (it interrupts the fix jobs: prefer a moment when none runs);
`qc-captures` for `capture/qc_captures.py` and its prompt; `qc-deliver` for `capture/deliver.py`; `qc-site`
for `capture/qc_site.py` (the page's own files are read on each request).

## Capture QC

Built 2026-12-04 (`capture/qc_captures.py`, `capture qc captures ...`): the production captures (the
capture pool's takes, `docs/POOL.md`) each looked at to accept it, retake it or drop its location,
apart from the rounds (a round finds faults in the pipeline to fix; capture QC decides on
deliverables).

1. **Found.** The reviewer daemon looks under the capture roots every 2 minutes (`capture_roots` in
   the QC settings; default `out/pool/takes`) for a finished take (`take.json` with its finish time,
   and `package/`), and adds it to the game's captures ledger, `out/qc/captures/<game>/captures.json`,
   queued for a review. A capture's id is `<location>__<take folder>`.
2. **Prepared.** The CPU tools run once over the full capture into
   `out/qc/captures/<game>/<capture>/prep/` (at low priority): `temporal_flicker` over every camera
   filmed over time, `sweep_flicker --camera` per sweep, `qc_evidence`, `npc_tracks`, and
   `summary.json` with the numbers the review starts from (the roughest cameras, every pop, blip and
   brightness step, each sweep's worst poses, the NPC events). RDR2's first capture (Saint Denis,
   2026-12-04: 11,180 shots, 65 cameras over 120 clip frames, 10 sweeps) took 834 s, about 14 minutes
   on one core of the QC host's node; it is kept, so a review asked again (`queue --redo`) starts at
   once.
3. **Reviewed.** A sandboxed agent (`capture_model`, Sonnet; the reviewers' sandbox with the take
   read-only beside `prep/`; prompt `docs/qc/capture_reviewer.md`, whose category definitions are the
   round reviewer's word for word) writes `review/spots.json`: at most 10 spots ranked by what would
   most likely make Nathan reject the capture, each with categories, confidence, severity (minor,
   moderate, major), cameras, clip frames, evidence and the open finding it is, if any; and a
   suggestion (accept, look, retake, drop). It is a starting point for Nathan, not a verdict. Capture
   reviews have their own daemon, `capture qc captures watch` (process-host run `qc-captures`, in
   the QC host's job; up to `capture_agents`, 2, at once), so it restarts without touching the
   round reviewers and the fixers.
4. **Decided** by Nathan on the site: **accept** (deliver it); **retake** (capture the location
   again: this take does not count); **drop** (the location is unfit: demoted, its place in the quota
   opened for another). A retake or a drop needs a reason; `none` takes a decision back until the
   pool has acted on it.
5. **The pool acts** on retakes and drops: `capture qc captures decisions` (or
   `qc_captures.decisions()`) lists those not acted on, with the location, the job and the take;
   the pool requeues the location (retake) or demotes it (`capture pool demote`), and marks it with
   `capture qc captures handled <game> <capture> --note "..."`. `qc_captures.counts(game)` says what
   a quota may count: accepted and undecided captures.
6. **Promoted.** Any spot, or a finding Nathan describes, goes into the game's findings ledger
   (`capture qc captures promote <game> <capture> --spot N`, or the site's buttons): an open finding
   (source `capture`, with the capture's id) from the game's id counter, which the next round's
   reviewer is asked about and the fixers take like any other.

Captures could also be pinned to a QC round (`capture submit ... --qc-round N` records it in the
take; the round's tag `qc/<game>/round-NN` names its code); the pool's takes record their commit
instead, shown on each capture. Showing a round's captures on its page is not built.

## History

The Windows-era rounds were imported on 2026-12-02 (`capture qc import`): rounds hard-linked from
`out/qc_out/` into `out/qc/`, their feedback from `out/qc_in/`, each game's ledger rebuilt by
replaying its rounds (an earlier finding a round's reviewer neither reported again nor listed as
gone became `unknown`, "found when importing"), the master session's triage files
(`out/qc_out/triage_<game>_roundNN.json`) taken in as triage notes, each game's counter set past its
highest id. Unreviewed rounds then were queued: KCD 3 (KCD 2 was superseded before review), GTA V 4,
RDR2 2, Cyberpunk 5. The first rounds reviewed on CoreWeave are these.

The Windows-era S3 exchange (`capture qc pull/push`, `tools/qc_round.py --upload`,
`s3://data-interns/nathan.reilly/transfer-qc/`) still works, for a round reviewed elsewhere; the loop
does not use it.

## The master session's runbook

What the CoreWeave session does to run the loop. Everything it needs is here and in the files above.

**Every time it starts (or resumes):**
1. `capture qc status`, `process-host status`, `capture qc events`: what is queued, what is being
   reviewed, what waits for it. If `qc-site` or `qc-review` is not running, `add` it again (above).
2. Watch `out/qc_site/events/` for new `*.json` without `.done` (a Monitor polling
   `capture qc events`), and handle each as below. Never ignore one; mark it done only when handled.

**On `review_done <game> <round>`:** a game the fixers take (`capture qc fix status`: not held, in
`games` if that is set) needs nothing more than a look at the summary: its fix job follows by itself.
For a held game the master session does the fix itself:
1. Read `feedback/report.md` and `findings.json`: the findings, the carried ids, the reviewer's
   requests and problems. The site shows the same with the evidence.
2. Triage every finding: check it against the round's frames and the tools (reviewers are allowed
   false positives; a missed fault is worse than a false one). Record each with
   `capture qc triage <game> <id> --status fixed|open|not_a_fault --note "what and the numbers"
   [--commit <fix>]`; `--close` only for something by design. Unknown (carried) ids too.
3. Fix what can be fixed, by priority: confidence 3 first, Nathan's agrees and his own findings
   before agents' alone. Measure each fix (BACKLOG, VISUAL_CHECKS.md, the adapter's docstring get
   the numbers), commit and push.
4. Act on the reviewer's requests for tools and data (`tools/`, with its line in VISUAL_CHECKS.md);
   these are part of the loop too.
5. Retake the comparison set and build the next round (above). Tell Nathan in a line or two what the
   round found and what the next round carries; mark the event done.

**On `human_submit <game> <round>`:** read the submission file (its verdicts, comments, new findings
with their ids, and the note). Nathan's findings and his agrees come first in the fix order; a
disagree on a finding means look again before fixing it, and say what you conclude (`qc triage`
note). If the round he reviewed is not the game's newest, check whether a newer round's review
already covers it (the ledger's history) before acting. Answer his note in the conversation if it
asks something. Mark the event done.

**On `fix_ready <game> <round>`** (a fix outside `adapters/<game>/`, or one the gate refused): read
the job's hand-off and the diff (`git log -p master..fix/<game>-round-NN`). Shared code must keep
every other game's default behaviour and the capture pool's runs unchanged. Approve
(`capture qc fix approve <job>`; after a hand merge, `--merged <sha>`), or deny with what to change
(`capture qc fix deny <job> --note "..."`). Add the hand-off's `docs` text to README/VISUAL_CHECKS.md
and answer its `questions` (or take them to Nathan). Mark the event done.

**On `fix_merged`:** read the hand-off's summary and `docs`, add the docs text, tell Nathan in a line
when a fix matters. **On `install_changed`:** the merged scripts or install steps reach the shared
install only by `capture install <game>` (`--only scripts` for scripts): ask the capture pool first
(RDR2 and GTA V instances hard-link the installed game's big files). **On `fix_failed`,
`fix_round_failed`, `fix_nothing`, `fix_touched_installed_game`, `fix_host_error`:** read the job's
folder (`out/qc/fix/jobs/<job>/`), fix the cause; a `fix_failed` with `login_failed` (the Claude login
reached its limit: every agent stops, reviewers too) needs Nathan's `/login`, then the job's
uncommitted work committed on its branch in the slot's clone and the branch fetched into the main
repository (a resumed job starts from it), then `deny` with a note resumes it (2026-12-04); `capture qc fix round <game>` runs a failed round
job again, `deny` sends a fix back, `release`/`hold` decide whether the fixers take the game again.

**On `review_failed`:** read `feedback/agent_stderr.log` and the last `agent_output*.json`; fix the
cause (the prompt, the sandbox, a tool) and `capture qc enqueue <game> <round> --redo`.

**Capture QC events:** `capture_reviewed` needs nothing (Nathan decides on the site); tell him in a
line when a review suggests retake or drop. `capture_review_failed`: read
`out/qc/captures/<game>/<capture>/run.log`, `prep.log` and `review/agent_stderr.log`, fix the cause,
`capture qc captures queue <game> <capture> --redo`. `capture_decided`: a retake or a drop is the
pool's to act on (`capture qc captures decisions`); if the pool session is not running, act on it
with its commands and mark it `handled`. (Not running since 2026-12-04 evening, see above.) The STDM Data Hub followed capture QC by itself: the run
qc-deliver (`capture deliver --watch`) ships every reviewed capture not rejected outright and rewrites
its QC tag when Nathan's verdict changes (README, "Accepted captures on the STDM Data Hub"); a failed
ship is in the capture's ledger entry (`delivery.failed`) and is tried again after an hour.
`capture_promoted`: a new open finding; for a held game the master session fixes it, otherwise the fixers take it.

**Rules:**
- Commits and pushes of loop work (fixes, tools, the prompt, this document) are part of the loop
  (Nathan, 2026-11-24): no need to ask. Commit messages: brief conventional subjects.
- Never edit `ledger.json`, `findings.json` or `state.json` by hand: `qc triage`, `qc report`,
  `qc enqueue` keep them consistent.
- Never rebuild a reviewed round; never delete a round or its feedback.
- The reviewer prompt (`docs/qc/reviewer.md`) is changed only deliberately, and the change is named
  in the next round's `--changes` or `--tools-new`.
- Slurm: at most three jobs besides the VS Code one (Nathan); the QC host is one of them.
- Rounds per game and when a game leaves the loop are Nathan's call. A game may stop early when a
  round has no confidence-3 finding and no confidence-2 finding survives triage: say so to Nathan.
