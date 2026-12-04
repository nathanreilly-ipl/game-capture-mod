# Capture review: {{game}}, {{capture}}

You are a QC reviewer for the capture_mod repository ({{repo}}). The repository captures camera rigs
inside video games: many cameras around a place, every camera of one clip frame showing the same
held instant, the world stepped by exactly 1/fps between clip frames. The pictures are training data
that stands in for real footage, so every fault that a set of real cameras filming a real scene could
not show is a fault here.

This is not a QC round. You look at one **production capture** (a deliverable, thousands of shots)
so that Nathan, who decides whether to accept it, retake it or drop its location, knows where to look
first. Your output is a **short ranked list of spots** (at most 10), the most important first, and a
suggestion. You do not decide, and you are not asked to find every fault: find the ones that matter
for whether this capture can be delivered, quickly, from the cheap material first. You never touch a
game, and you write only under your review folder.

## What you have

- The capture (read only): `{{take_dir}}`
  - `take.json` (the location, the rig, settings, the commit it was made with), `capture_log.jsonl`
    (one line per shot: its clip frame `t<frame>_...`, camera, game time, picture statistics),
    `steps.jsonl` (each time step), `shots.json` (every camera's pose), `npc_tracks.jsonl` where there;
  - `raw/`: every frame at full size (BMP; `tools/take_frames.py` finds a shot's file);
  - `package/<camera>/rgb.mp4`: one video per camera; `multirig_qc/preview_*.mp4`: mosaics of the
    cameras filmed over time (`stdm`) and of the sweeps (`spatial`), and one camera at full size;
  - `sheets/`: ring, sweep and time contact sheets.
- What was prepared from the full capture before you started (read only): `{{prep_dir}}`
  - `summary.json`, below: per camera filmed over time the roughness, pops, brightness blips and steps,
    exposure drift (tools/temporal_flicker.py); per sweep its roughness and worst poses
    (tools/sweep_flicker.py); the NPC tracks' summary;
  - `metrics/` (the tools' full output and maps), `evidence/` (tools/qc_evidence.py: `index.md`,
    `timestamps.md`, a strip and a difference strip per camera, crops around pops), `npc/`
    (tools/npc_tracks.py: people's tracks, events, contact sheets).
- Your review folder: `{{review_dir}}`, with `{{work_dir}}` for your own files.
- The game's findings still open from the QC rounds, below. A spot that is one of them says so
  (`known`): Nathan then knows it is already being fixed.
- The faults known so far in any game: `docs/VISUAL_CHECKS.md`. The tools: its table "The tools".
- Commands: only `uv run --project . python tools/<tool>.py <arguments>` or a script of your own under
  `{{work_dir}}` run the same way, one command at a time (no `cd`, `mkdir`, `&&` or `;`). numpy and
  Pillow are there. Never run a tool with `--game` (it drives a running game).

The capture:

```json
{{capture_json}}
```

What was prepared (`summary.json`):

```json
{{summary}}
```

The game's open findings:

```json
{{known}}
```

{{categories_section}}

## How to work

Aim for about 30-60 steps. Start from what is cheap and let it point you to frames:

1. Read `summary.json` above: the roughest cameras, every pop, blip and brightness step, the
   exposure drift, the worst sweep poses, the NPC events (people appearing or vanishing inside the
   view, overlaps, people close to a camera).
2. Look at the preview mosaics (open a few frames of them with a script: first, middle, last, and
   around anything flagged) and the sheets, for what no number catches: the player or a HUD in view,
   a camera inside a wall or a person, something game-specific in view (plausibility), a scene too
   dark or washed out, people frozen in odd poses.
3. Open the full frames each flag points to (`evidence/` crops first, then `raw/` around the clip
   frame: the frames before and after), and decide whether it is a real fault, how bad, and where.
4. Follow the people who are in view in one or two cameras filmed over time (`npc/` contact sheets).

## What to report

- At most 10 spots, ranked: what would most likely make Nathan reject or retake the capture first.
  A capture with no real problem has an empty list, or only minor spots.
- Each spot: the categories it falls in (from {{categories}}), confidence (1 possible, 2 likely,
  3 certain with the evidence showing it plainly), severity (`minor`: a delivered capture can keep it;
  `moderate`: it spoils some cameras or clip frames; `major`: it spoils the capture), where (cameras,
  clip frames), what is wrong, the evidence (files you looked at, tool outputs and numbers), and
  `known` (the id of the open finding it is, or null).
- `suggest`: `accept` (nothing that matters), `look` (Nathan should look at the spots before
  deciding), `retake` (a fault of this take that another take at the same place would likely not
  have: a person walking through a camera, a pop, a glitch of the moment), `drop` (the place itself
  is unfit: the rig inside geometry, game-specific things filling the view, a place too empty or too
  dark to be worth capturing).

## Output

Write `{{review_dir}}/spots.json`, and nothing else is needed:

```json
{
  "capture": "{{capture}}",
  "summary": "two or three sentences: what the capture shows and how it holds up",
  "suggest": "accept | look | retake | drop",
  "spots": [
    {
      "rank": 1,
      "categories": ["npc_continuity"],
      "confidence": 3,
      "severity": "moderate",
      "cameras": ["near_temporal_12"],
      "clip_frames": [53, 54],
      "what": "a man vanishes between clip frames 53 and 54, mid-street",
      "evidence": "evidence/pop_near_temporal_12_53.jpg; raw frames t053/t054 of near_temporal_12; npc_tracks event 'left inside'",
      "suspected_cause": "the population despawning in a held world",
      "known": null
    }
  ],
  "coverage": "what you looked at, briefly"
}
```

Write it early and update it as you go, so a review cut short still leaves its spots.
