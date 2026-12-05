"""Capture QC (docs/QC_LOOP.md, "Capture QC"): the production captures (the capture pool's takes), each
looked at to accept it, retake it or drop its location. Apart from the QC rounds: a round finds faults in
the pipeline to fix; capture QC decides on deliverables. Game-agnostic.

    capture qc captures watch                           the daemon (process-host run qc-captures)
    capture qc captures list [--game G]                 the captures, their review and decision
    capture qc captures sync                            finds new captures (the daemon does it itself)
    capture qc captures queue <game> <capture> [--redo [--fresh]] a capture's review queued (again)
    capture qc captures review <game> <capture>         one capture reviewed now, in this process
    capture qc captures decide <game> <capture> accept|retake|drop|none [--reason]
    capture qc captures promote <game> <capture> [--spot N] [--what ...]   into the findings ledger
    capture qc captures decisions [--all]               the decisions the pool has still to act on
    capture qc captures handled <game> <capture> [--note]   the pool acted on one

Where things are:

    <capture root>/<location>/<rig>/<take>/  a capture: a take folder with take.json (finished) and
                                        package/. Roots: `capture_roots` in the QC settings (default
                                        out/pool/takes, the capture pool's)
    out/qc/captures/<game>/captures.json     the game's captures ledger: per capture its take, its
                                        review (state, spots) and Nathan's decision with its history
    out/qc/captures/<game>/<capture>/prep/   what its review is given besides the take, made from the
                                        full take by the CPU tools: metrics/ (temporal_flicker over
                                        every camera filmed over time, sweep_flicker per sweep),
                                        evidence/ (qc_evidence), npc/ (npc_tracks), summary.json
    out/qc/captures/<game>/<capture>/review/ the reviewer's prompt.md, spots.json, output and work/

A capture's way: found (`sync`: a finished take under a root) -> queued -> prepared (minutes of CPU) ->
reviewed by a sandboxed agent (`capture_model`, Sonnet; docs/qc/capture_reviewer.md), which writes a short
ranked list of spots for Nathan to look at first, not a verdict -> decided by Nathan on the QC site:
accept; retake (the location captured again); drop (the location demoted, its place in the quota opened
for another) -> the pool acts on retake and drop (`decisions()`, then `handled()`). Any spot, or a note of
Nathan's, can be promoted into the game's findings ledger (capture/qc.py), where it is open like any
reviewer's finding, so its fix goes through the fixers and the rounds.

Capture reviews run in their own daemon (`capture qc captures watch`, process-host run qc-captures; up
to `capture_agents` at once), apart from the round reviewers and the fixers (`capture qc host`), so
either restarts without the other.
"""
import contextlib
import datetime
import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid

from . import paths, qc, qc_sandbox
from .util import read_json, write_json

ROOT = os.path.join(qc.ROOT, "captures")
PROMPT = os.path.join(qc.REPO, "docs", "qc", "capture_reviewer.md")
ACTIONS = ("accept", "retake", "drop")
SEVERITIES = ("minor", "moderate", "major")
SUGGEST = ("accept", "look", "retake", "drop")
DEFAULTS = {"capture_roots": None, "capture_model": "sonnet", "capture_timeout_min": 90, "capture_auto": True,
            "capture_prep_timeout_min": 120, "capture_sync_s": 120, "capture_agents": 2, "capture_max_passes": 3}
REVIEW_STATES = ("none", "queued", "running", "reviewed", "failed")


def settings(**over):
    s = dict(DEFAULTS, **qc.settings())
    s.update({k: v for k, v in over.items() if v is not None})
    return s


def roots(s=None):
    s = s or settings()
    return [os.path.realpath(r) for r in (s.get("capture_roots") or [os.path.join(paths.OUT, "pool", "takes")])]


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def capture_id(take_json, take_dir):
    return "%s__%s" % (take_json["location"]["id"], os.path.basename(os.path.normpath(take_dir)))


def game_dir(game):
    return os.path.join(ROOT, game)


def capture_dir(game, cid):
    return os.path.join(ROOT, game, cid)


def prep_dir(game, cid):
    return os.path.join(capture_dir(game, cid), "prep")


def review_dir(game, cid):
    return os.path.join(capture_dir(game, cid), "review")


def ledger_path(game):
    return os.path.join(game_dir(game), "captures.json")


def load(game):
    p = ledger_path(game)
    return read_json(p) if os.path.exists(p) else {"game": game, "captures": {}}


def games():
    return sorted(g for g in os.listdir(ROOT) if os.path.exists(ledger_path(g))) if os.path.isdir(ROOT) else []


@contextlib.contextmanager
def _ledger(game):
    """The game's captures ledger, read and written under the QC state lock."""
    with qc._locked():
        led = load(game)
        yield led
        write_json(ledger_path(game), led)


def get(game, cid):
    e = load(game)["captures"].get(cid)
    if not e:
        raise SystemExit("%s is not a capture of %s (capture qc captures list --game %s)" % (cid, game, game))
    return e


# --- finding captures ----------------------------------------------------------------------------
def scan(s=None):
    """[(take.json, take folder)] for every done take under the capture roots: take.json marked done
    (status "done", a `done` time), which the pool's worker writes as its very last step, after the
    package, sheets, provider QC and previews. Until 2026-12-05 a finish time and a package/ folder were
    taken for done: the pool writes both about 30 minutes before a multirig take is complete, and three
    RDR2 captures were found, prepared and reviewed with 6 of their 146 videos and no previews."""
    out = []
    for r in roots(s):
        for tj in sorted(glob.glob(os.path.join(r, "*", "*", "*", "take.json"))):
            d = os.path.dirname(tj)
            try:
                t = read_json(tj)
            except (OSError, ValueError):
                continue
            if (t.get("done") or t.get("status") == "done") and (t.get("location") or {}).get("id"):
                out.append((t, d))
    return out


def _media(d):
    """The take's files the site shows, relative to the take: preview videos, sheets."""
    rel = lambda ps: sorted(os.path.relpath(p, d) for p in ps)   # noqa: E731
    return {"previews": rel(glob.glob(os.path.join(d, "multirig_qc", "preview_*.mp4"))),
            "videos": rel(glob.glob(os.path.join(d, "package", "*", "rgb.mp4"))),
            "sheets": rel(glob.glob(os.path.join(d, "sheets", "*.png")))}


def _entry(t, d):
    st = t.get("settings") or {}
    return {"id": capture_id(t, d), "game": t["game"], "take_dir": os.path.realpath(d),
            "location": {k: t["location"].get(k) for k in ("id", "title", "place") if t["location"].get(k) is not None},
            "rig": t.get("rig"), "rig_key": os.path.basename(os.path.dirname(os.path.normpath(d))),
            "job_id": t.get("job_id"), "commit": t.get("commit"), "qc_round": st.get("qc_round"),
            "started": t.get("started"), "finished": t.get("finished"), "shots": t.get("n_shots"),
            "seconds": t.get("seconds"), "clock": t.get("clock"), "weather": (t.get("render") or {}).get("weather"),
            "clip_frames": int(st.get("last_frame") or 0) or None, "media": _media(d), "found_at": _now(),
            "review": {"state": "none"}, "decision": None, "history": [], "promoted": []}


def sync(s=None, log=print):
    """New finished takes into their game's ledger, queued for a review when `capture_auto`. Returns the
    new capture ids."""
    s = s or settings()
    new = []
    by_game = {}
    for t, d in scan(s):
        by_game.setdefault(t["game"], []).append((t, d))
    for game, found in by_game.items():
        have = load(game)["captures"]
        fresh = [(t, d) for t, d in found if capture_id(t, d) not in have]
        if not fresh:
            continue
        with _ledger(game) as led:
            for t, d in fresh:
                e = _entry(t, d)
                if e["id"] in led["captures"]:
                    continue
                if s.get("capture_auto"):
                    e["review"] = {"state": "queued", "queued_at": _now()}
                e["history"].append({"kind": "found", "at": _now()})
                led["captures"][e["id"]] = e
                new.append(e["id"])
                log("%s capture %s: found%s" % (_now(), e["id"], ", review queued" if s.get("capture_auto") else ""))
    return new


# --- the review queue ----------------------------------------------------------------------------
def _set_aside(path):
    if os.path.isdir(path):
        n = 1
        while os.path.exists("%s.try%d" % (path, n)):
            n += 1
        os.rename(path, "%s.try%d" % (path, n))


def enqueue(game, cid, redo=False, fresh=False):
    """A capture's review queued (again). The take's media list is read again every time; `fresh` also
    sets its prep/ aside, so the numbers are made again from the take as it is now (a take reviewed
    before it was complete)."""
    with _ledger(game) as led:
        e = led["captures"].get(cid)
        if not e:
            raise SystemExit("%s is not a capture of %s" % (cid, game))
        r = e.get("review") or {}
        if r.get("state") == "running":
            raise SystemExit("%s is being reviewed now" % cid)
        if r.get("state") == "reviewed" and not redo:
            raise SystemExit("%s is reviewed already: --redo to review it again" % cid)
        _set_aside(review_dir(game, cid))
        if fresh:
            _set_aside(prep_dir(game, cid))
        if os.path.isdir(e.get("take_dir") or ""):
            e["media"] = _media(e["take_dir"])
        e["review"] = {"state": "queued", "queued_at": _now()}
        e["history"].append({"kind": "queued", "at": _now()})
    return e


def waiting():
    """[(game, capture)] queued for a review, first in first out."""
    out = []
    for g in games():
        for cid, e in load(g)["captures"].items():
            if (e.get("review") or {}).get("state") == "queued":
                out.append((e["review"].get("queued_at", ""), g, cid))
    return [(g, c) for _, g, c in sorted(out)]


def _set_review(game, cid, **values):
    with _ledger(game) as led:
        e = led["captures"][cid]
        e["review"] = dict(e.get("review") or {}, **values)
        return e


def requeue_interrupted(log=print):
    """Reviews left running by a daemon that stopped: queued again (what was prepared is kept)."""
    for g in games():
        for cid, e in load(g)["captures"].items():
            if (e.get("review") or {}).get("state") == "running":
                _set_review(g, cid, state="queued", note="interrupted; queued again")
                log("%s capture %s: interrupted review queued again" % (_now(), cid))


class Reviews:
    """The capture reviews the reviewer daemon (capture/qc.py watch) runs: each one a child process
    (`capture qc captures run-one`) that prepares, runs the sandboxed agent and records the outcome."""

    def __init__(self, s=None, log=print):
        self.s = s or settings()
        self.log = log
        self.running = {}            # (game, cid) -> Popen
        self.last_sync = 0.0
        requeue_interrupted(log)

    def tick(self, free):
        """Finished reviews collected; new captures found every capture_sync_s; up to `free` started."""
        for k, p in list(self.running.items()):
            if p.poll() is not None:
                del self.running[k]
                e = load(k[0])["captures"].get(k[1]) or {}
                if (e.get("review") or {}).get("state") == "running":    # it died before recording
                    _set_review(k[0], k[1], state="failed", finished_at=_now(), note="the review process ended (exit %s)" % p.returncode)
                    _event("capture_review_failed", k[0], k[1], note="the review process ended (exit %s)" % p.returncode)
                self.log("%s capture %s: review process ended (exit %s)" % (_now(), k[1], p.returncode))
        if time.time() - self.last_sync > float(self.s.get("capture_sync_s") or 120):
            self.last_sync = time.time()
            try:
                sync(self.s, log=self.log)
            except Exception as e:      # a capture root that cannot be read must not stop the daemon
                self.log("%s captures sync: %s: %s" % (_now(), type(e).__name__, e))
        for g, cid in waiting():
            if free <= len(self.running):
                break
            if (g, cid) in self.running:
                continue
            os.makedirs(capture_dir(g, cid), exist_ok=True)
            log = open(os.path.join(capture_dir(g, cid), "run.log"), "ab")
            _set_review(g, cid, state="running", started_at=_now())
            p = subprocess.Popen([sys.executable, "-m", "capture", "qc", "captures", "run-one", g, cid],
                                 stdout=log, stderr=subprocess.STDOUT, cwd=qc.REPO)
            log.close()
            self.running[(g, cid)] = p
            self.log("%s capture %s: review started (pid %d)" % (_now(), cid, p.pid))

    def count(self):
        return len(self.running)

    def status(self):
        return " | ".join("capture %s" % c for _, c in self.running)

    def stop(self):
        for p in self.running.values():
            p.terminate()
        for p in self.running.values():
            try:
                p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                p.kill()


def watch(**over):
    """Capture reviews for good (process-host run qc-captures): finds new captures, runs up to
    capture_agents reviews at once. On SIGTERM it stops them and exits 143; started again, it queues
    them again (what was prepared is kept)."""
    s = settings(**over)
    n = max(1, int(s.get("capture_agents") or 1))
    stop = {"now": False}

    def on_signal(signum, frame):
        stop["now"] = True
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    out = lambda m: print(m, flush=True)       # noqa: E731
    r = Reviews(s, log=out)
    out("qc captures watch: up to %d reviews; roots %s; polling every %ss" % (n, ", ".join(roots(s)), s["watch_poll_s"]))
    last = 0.0
    while not stop["now"]:
        try:
            r.tick(n)
        except Exception as e:      # a fault in the bookkeeping must not stop the daemon
            out("%s captures: %s: %s" % (_now(), type(e).__name__, e))
        if time.time() - last > 600:
            out("%s %s" % (_now(), r.status() or "no capture review"))
            last = time.time()
        for _ in range(int(s["watch_poll_s"])):
            if stop["now"]:
                break
            time.sleep(1)
    r.stop()
    out("qc captures watch: stopped")
    sys.exit(143)


# --- one review: prepare, the agent, the outcome ---------------------------------------------------
_child = {"p": None}


def _on_term(signum, frame):
    p = _child["p"]
    if p is not None and p.poll() is None:
        p.terminate()
    raise SystemExit(143)


def _run(cmd, timeout_s, log, cwd=qc.REPO, **kw):
    """A tool run to its end (or its timeout), killed with this process."""
    log.write(("$ %s\n" % " ".join(cmd)).encode())
    log.flush()
    p = subprocess.Popen(cmd, cwd=cwd, stdout=kw.pop("stdout", log), stderr=subprocess.STDOUT,
                         preexec_fn=(lambda: os.nice(10)) if hasattr(os, "nice") else None, **kw)
    _child["p"] = p
    try:
        return p.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        log.write(b"(timed out)\n")
        return None
    finally:
        _child["p"] = None


def _cameras(take):
    """{camera: number of clip frames} from the take's accepted shots (t<frame>_<camera>_<index>)."""
    import re
    frames = {}
    with open(os.path.join(take, "capture_log.jsonl"), encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            m = re.match(r"t(\d+)_(.+)_(\d+)$", r.get("name", ""))
            if r.get("accepted") and m:
                frames.setdefault(m.group(2), set()).add(int(m.group(1)))
    return {c: len(v) for c, v in frames.items()}


def _jsonl(text):
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


def prepare(game, cid, s=None, log=None):
    """prep/ from the full take (skipped when prep/summary.json is there): the flicker tools, the
    evidence, the NPC tracks, and summary.json with the numbers the review starts from."""
    s = s or settings()
    e = get(game, cid)
    take, d = e["take_dir"], prep_dir(game, cid)
    if os.path.exists(os.path.join(d, "summary.json")):
        return read_json(os.path.join(d, "summary.json"))
    os.makedirs(d, exist_ok=True)
    own = log is None
    log = log or open(os.path.join(capture_dir(game, cid), "prep.log"), "ab")
    t0 = time.time()
    tools = os.path.join(qc.REPO, "tools")
    py = [sys.executable]
    lim = float(s.get("capture_prep_timeout_min") or 120) * 60
    metrics = os.path.join(d, "metrics")
    os.makedirs(metrics, exist_ok=True)
    cams = _cameras(take)
    clip = sorted(c for c, n in cams.items() if n >= 3)
    sweeps = sorted(c for c, n in cams.items() if n < 3 and "sweep" in c)
    summary = {"capture": cid, "game": game, "take": take, "cameras": cams, "tools": {}}
    # the cameras filmed over time: roughness, blips, exposure drift, pops (temporal_flicker)
    out = os.path.join(metrics, "temporal_flicker.jsonl")
    with open(out, "wb") as f:
        code = _run(py + [os.path.join(tools, "temporal_flicker.py"), take, "--out", metrics], lim, log, stdout=f)
    tf = _jsonl(open(out, encoding="utf-8").read())
    summary["tools"]["temporal_flicker"] = code
    worst = sorted(tf, key=lambda m: -(m.get("roughness") or 0))[:8]
    summary["temporal"] = {
        "cameras": len(tf),
        "roughest": [{k: m.get(k) for k in ("camera", "roughness", "share_over_12", "worst")} for m in worst],
        "pops": [{"camera": m["camera"], "pops": m.get("pops")} for m in tf if m.get("pop_count")],
        "brightness_blips": [{"camera": m["camera"], "blips": m.get("brightness_blips")} for m in tf if m.get("brightness_blips")],
        "brightness_step_flags": [{"camera": m["camera"], "flags": m.get("brightness_step_flags")} for m in tf
                                  if m.get("brightness_step_flags")],
        "exposure_drift": {m["camera"]: m.get("exposure_drift") for m in tf},
    }
    # each sweep at its one instant (sweep_flicker, its own camera's poses only)
    summary["sweeps"] = []
    for c in sweeps:
        with open(os.path.join(metrics, "sweep_flicker_%s.jsonl" % c), "wb") as f:
            code = _run(py + [os.path.join(tools, "sweep_flicker.py"), take, "--camera", c,
                              "--out", os.path.join(metrics, "sweep_" + c)], lim, log, stdout=f)
        r = _jsonl(open(os.path.join(metrics, "sweep_flicker_%s.jsonl" % c), encoding="utf-8").read())
        summary["sweeps"].append(dict(r[-1], camera=c) if r else {"camera": c, "error": "exit %s" % code})
    # evidence (strips, differences, pops) and the NPC tracks
    summary["tools"]["qc_evidence"] = _run(py + [os.path.join(tools, "qc_evidence.py"), take, "--out",
                                                 os.path.join(d, "evidence")], lim, log)
    if os.path.exists(os.path.join(take, "npc_tracks.jsonl")):
        summary["tools"]["npc_tracks"] = _run(py + [os.path.join(tools, "npc_tracks.py"), take, "--out",
                                                    os.path.join(d, "npc"), "--draw", "near_temporal_00,near_moving",
                                                    "--sheet-only"], lim, log)
        nj = os.path.join(d, "npc", "npc_tracks.json")
        if os.path.exists(nj):
            n = read_json(nj)
            summary["npc"] = {k: n.get(k) for k in ("people", "events", "overlaps", "close_to_camera") if k in n}
    summary["seconds"] = round(time.time() - t0, 1)
    write_json(os.path.join(d, "summary.json"), summary)
    if own:
        log.close()
    return summary


def _known(game):
    """The game's open findings, briefly (the reviewer says when a spot is one of them)."""
    return [{k: f.get(k) for k in ("id", "categories", "what", "status") if f.get(k) is not None}
            for f in qc.known_findings(game, 10 ** 6)]


def categories_section():
    """The round reviewer's "## The categories" section (docs/qc/reviewer.md), word for word."""
    text = open(qc.PROMPT, encoding="utf-8").read()
    a = text.index("## The categories")
    b = text.index("\n## ", a + 3)
    return text[a:b].strip()


def prompt(game, cid, s=None):
    s = s or settings()
    e = get(game, cid)
    d = review_dir(game, cid)
    sp = os.path.join(prep_dir(game, cid), "summary.json")
    values = {
        "game": game, "capture": cid, "take_dir": e["take_dir"], "prep_dir": prep_dir(game, cid), "review_dir": d,
        "work_dir": os.path.join(d, "work"), "repo": qc.REPO, "categories": ", ".join(qc.CATEGORIES),
        "capture_json": json.dumps({k: e.get(k) for k in ("location", "rig", "commit", "started", "finished", "shots",
                                                          "seconds", "clock", "weather", "clip_frames", "media")}, indent=1),
        "summary": open(sp, encoding="utf-8").read() if os.path.exists(sp) else "(no summary.json: prepare failed)",
        "known": json.dumps(_known(game), indent=1), "categories_section": categories_section(),
    }
    text = open(PROMPT, encoding="utf-8").read()
    for k, v in values.items():
        text = text.replace("{{%s}}" % k, v)
    return text


def agent_command(game, cid, s, session_id=None, resume=None):
    e = get(game, cid)
    if s.get("agent_cmd"):
        return qc.agent_command(game, 0, s)
    return ([qc._claude(s), "-p", "--model", s["capture_model"], "--output-format", "json", "--strict-mcp-config",
             "--add-dir", e["take_dir"], "--add-dir", capture_dir(game, cid)] +
            (["--resume", resume] if resume else ["--session-id", session_id]) + ["--allowedTools"] + list(s["allowed_tools"]))


def validate(data):
    """spots.json as the prompt asks for it; raises ValueError."""
    if not isinstance(data, dict) or not isinstance(data.get("spots"), list):
        raise ValueError("spots.json needs a list under spots")
    if data.get("suggest") not in SUGGEST:
        raise ValueError("suggest must be one of %s" % ", ".join(SUGGEST))
    if not str(data.get("summary", "")).strip():
        raise ValueError("spots.json needs a summary")
    for i, sp in enumerate(data["spots"]):
        cats = sp.get("categories") or []
        if not cats or any(c not in qc.CATEGORIES for c in cats):
            raise ValueError("spot %d: categories must be some of %s" % (i + 1, ", ".join(qc.CATEGORIES)))
        if sp.get("confidence") not in (1, 2, 3):
            raise ValueError("spot %d: confidence must be 1, 2 or 3" % (i + 1))
        if sp.get("severity") not in SEVERITIES:
            raise ValueError("spot %d: severity must be one of %s" % (i + 1, ", ".join(SEVERITIES)))
        if not str(sp.get("what", "")).strip():
            raise ValueError("spot %d: what is missing" % (i + 1))
        for k in ("cameras", "clip_frames"):
            if not isinstance(sp.get(k, []), list):
                raise ValueError("spot %d: %s must be a list" % (i + 1, k))
    return data


MIN_FRAMES = 12
CONTINUE = """Your review of the capture {capture} is not finished (pass {n} of {max}):
{gaps}
Look at the frames as the prompt says (tools/clip_strip.py into {work_dir}, then open the JPEG), then
update spots.json: each spot of confidence 2 or 3 lists in `looked_at` the pictures you opened for it,
and `coverage.frames_opened` every picture you opened. Change a spot's confidence, severity or rank, or
drop it, where the pictures say so."""


def gaps(data):
    """What a review still owes: spots of confidence 2-3 judged on no picture, too few pictures opened."""
    out = []
    for sp in data.get("spots", []):
        if int(sp.get("confidence") or 0) >= 2 and not sp.get("looked_at"):
            out.append("- spot %s (%s): no picture opened for it (looked_at is empty)" % (sp.get("rank"), str(sp.get("what", ""))[:70]))
    cov = data.get("coverage")
    opened = cov.get("frames_opened") if isinstance(cov, dict) else None
    if len(opened or []) < MIN_FRAMES:
        out.append("- coverage.frames_opened lists %d pictures: at least %d (the ring cameras' and the moving camera's "
                   "full frames, the strips around each spot)" % (len(opened or []), MIN_FRAMES))
    return out


def _agent(game, cid, s, text, n, session_id=None, resume=None):
    """One pass of the capture reviewer; returns its exit code."""
    d = review_dir(game, cid)
    cmd = agent_command(game, cid, s, session_id, resume=resume)
    env = dict(os.environ, QC_GAME=game, QC_CAPTURE=cid, QC_TAKE_DIR=get(game, cid)["take_dir"], QC_REVIEW_DIR=d)
    if qc_sandbox.enabled(s, cmd_is_claude=not s.get("agent_cmd")):
        sbx = os.path.join(capture_dir(game, cid), "sandbox")
        cmd, env = qc_sandbox.wrap(cmd, env, round_dir=prep_dir(game, cid), feedback_dir=d, sbx=sbx, s=s,
                                   extra_ro=[get(game, cid)["take_dir"]])
    name = "agent_output.json" if n == 1 else "agent_output_pass%d.json" % n
    with open(os.path.join(d, name), "wb") as out, open(os.path.join(d, "agent_stderr.log"), "ab") as err:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=out, stderr=err, cwd=qc.REPO, env=env)
        _child["p"] = p
        p.stdin.write(text.encode("utf-8"))
        p.stdin.close()
        try:
            code = p.wait(timeout=float(s["capture_timeout_min"]) * 60)
        except subprocess.TimeoutExpired:
            p.kill()
            code = p.wait()
        _child["p"] = None
    _set_review(game, cid, passes=n)
    return code


def run_one(game, cid, **over):
    """One capture's review in this process: prepare, the agent (sandboxed where the reviewers are),
    the outcome into the ledger and an event. Exit 0 when reviewed."""
    signal.signal(signal.SIGTERM, _on_term)
    s = settings(**over)
    _set_review(game, cid, state="running", started_at=_now(), pid=os.getpid())
    d = review_dir(game, cid)
    os.makedirs(os.path.join(d, "work"), exist_ok=True)
    try:
        with open(os.path.join(capture_dir(game, cid), "prep.log"), "ab") as log:
            summary = prepare(game, cid, s, log=log)
        text = prompt(game, cid, s)
        with open(os.path.join(d, "prompt.md"), "w", encoding="utf-8") as f:
            f.write(text)
        sid = str(uuid.uuid4())
        _set_review(game, cid, session_id=sid, model=s["capture_model"], prepared_s=summary.get("seconds"))
        code = _agent(game, cid, s, text, 1, session_id=sid)
        n = 1
        while not s.get("agent_cmd") and n < int(s.get("capture_max_passes") or 3):
            try:
                g = gaps(read_json(os.path.join(d, "spots.json")))
            except (OSError, ValueError):
                g = ["- spots.json is missing or not valid JSON: write it as the prompt's Output says"]
            if not g:
                break
            n += 1
            code = _agent(game, cid, s, CONTINUE.format(capture=cid, n=n, max=s["capture_max_passes"], gaps="\n".join(g),
                                                       work_dir=os.path.join(d, "work")), n, resume=sid)
        return finish(game, cid, code)
    except SystemExit:
        raise
    except Exception as ex:
        _set_review(game, cid, state="failed", finished_at=_now(), note="%s: %s" % (type(ex).__name__, ex))
        _event("capture_review_failed", game, cid, note="%s: %s" % (type(ex).__name__, ex))
        raise


def finish(game, cid, code):
    f = os.path.join(review_dir(game, cid), "spots.json")
    try:
        data = validate(read_json(f))
    except (OSError, ValueError) as ex:
        note = "spots.json missing or unusable (%s; exit %s)" % (ex, code)
        _set_review(game, cid, state="failed", finished_at=_now(), note=note)
        _event("capture_review_failed", game, cid, note=note)
        print("%s: FAILED, %s" % (cid, note))
        return 1
    spots = sorted(data["spots"], key=lambda sp: int(sp.get("rank") or 999))
    for i, sp in enumerate(spots):
        sp["rank"] = i + 1
    with _ledger(game) as led:
        e = led["captures"][cid]
        cov = data.get("coverage")
        e["review"] = dict(e.get("review") or {}, state="reviewed", finished_at=_now(), summary=data["summary"],
                           suggest=data["suggest"], spots=spots, note="; ".join(gaps(data)) or None,
                           coverage=cov.get("notes") if isinstance(cov, dict) else cov,
                           frames_opened=len(cov.get("frames_opened") or []) if isinstance(cov, dict) else None)
        e["history"].append({"kind": "reviewed", "suggest": data["suggest"], "spots": len(spots), "at": _now()})
    _event("capture_reviewed", game, cid, suggest=data["suggest"], spots=len(spots), summary=data["summary"][:500])
    print("%s: reviewed, %s, %d spots" % (cid, data["suggest"], len(spots)))
    return 0


# --- Nathan's decisions and what the pool does with them -----------------------------------------
def decide(game, cid, action, reason="", by="nathan"):
    """accept, retake (the location captured again), drop (the location demoted, its quota place
    opened) or none (the decision taken back). Retake and drop wait for the pool (`decisions`)."""
    if action not in ACTIONS + ("none",):
        raise SystemExit("action must be one of %s or none" % ", ".join(ACTIONS))
    if action in ("retake", "drop") and not str(reason).strip():
        raise SystemExit("a retake or a drop needs a reason")
    with _ledger(game) as led:
        e = led["captures"].get(cid)
        if not e:
            raise SystemExit("%s is not a capture of %s" % (cid, game))
        prev = e.get("decision")
        if prev and prev.get("handled") and prev["action"] in ("retake", "drop") and action != prev["action"]:
            raise SystemExit("%s: the pool has acted on its %s already (%s); decide on the new capture instead"
                             % (cid, prev["action"], prev["handled"].get("note", "")))
        dec = None if action == "none" else {"action": action, "reason": reason, "by": by, "at": _now(),
                                             "handled": {"at": _now(), "by": "qc", "note": "nothing to do"}
                                             if action == "accept" else None}
        e["decision"] = dec
        e["history"].append({"kind": "decision", "action": action, "reason": reason, "by": by, "at": _now()})
    _event("capture_decided", game, cid, action=action, reason=reason, by=by)
    return dec


def decisions(pending=True):
    """The retake and drop decisions, oldest first, with what the pool needs to act on them: the
    location, the job and the take. pending: only those not handled yet."""
    out = []
    for g in games():
        for cid, e in load(g)["captures"].items():
            dec = e.get("decision")
            if not dec or dec["action"] not in ("retake", "drop") or (pending and dec.get("handled")):
                continue
            out.append({"game": g, "capture": cid, "action": dec["action"], "reason": dec.get("reason"),
                        "at": dec["at"], "location": (e.get("location") or {}).get("id"), "job_id": e.get("job_id"),
                        "take_dir": e["take_dir"], "handled": dec.get("handled")})
    return sorted(out, key=lambda x: x["at"])


def handled(game, cid, note="", by="pool"):
    with _ledger(game) as led:
        e = led["captures"].get(cid)
        dec = (e or {}).get("decision")
        if not dec:
            raise SystemExit("%s has no decision" % cid)
        dec["handled"] = {"at": _now(), "by": by, "note": note}
        e["history"].append({"kind": "handled", "action": dec["action"], "by": by, "note": note, "at": _now()})
    return dec


def counts(game):
    """{accepted, retake, drop, undecided} for a game's captures: what a quota may count (accepted and
    undecided) and what it may not."""
    c = {"accept": 0, "retake": 0, "drop": 0, "undecided": 0}
    for e in load(game)["captures"].values():
        c[(e.get("decision") or {}).get("action") or "undecided"] += 1
    return c


# --- promotion into the findings ledger ----------------------------------------------------------
def _ledger_round(game):
    """The round a promoted finding belongs to: the game's last reviewed round, so that the next
    round's reviewer is asked about it."""
    st = qc.game_state(game)
    rnd = int(st.get("round") or 0)
    if st.get("state") in ("queued", "reviewing"):
        rnd -= 1
    return max(rnd, 0)


def promote(game, cid, spot=None, what=None, categories=None, confidence=None, cameras=None, clip_frames=None,
            by="nathan", note=""):
    """A spot of the capture's review (its rank), or a finding described here, into the game's findings
    ledger as an open finding (source capture). Returns its id."""
    e = get(game, cid)
    base = {}
    if spot is not None:
        spots = (e.get("review") or {}).get("spots") or []
        hit = [sp for sp in spots if int(sp.get("rank") or 0) == int(spot)]
        if not hit:
            raise SystemExit("%s has no spot %s" % (cid, spot))
        base = hit[0]
        if any(p.get("spot") == int(spot) for p in e.get("promoted", [])):
            raise SystemExit("spot %s of %s is promoted already" % (spot, cid))
    f = {"categories": categories or base.get("categories"), "what": what or base.get("what"),
         "confidence": int(confidence or base.get("confidence") or 2), "cameras": cameras or base.get("cameras"),
         "clip_frames": clip_frames or base.get("clip_frames"), "suspected_cause": base.get("suspected_cause")}
    if not f["categories"] or any(c not in qc.CATEGORIES for c in f["categories"]):
        raise SystemExit("categories must be some of %s" % ", ".join(qc.CATEGORIES))
    if not str(f["what"] or "").strip():
        raise SystemExit("a finding needs a description (--what)")
    rnd = _ledger_round(game)
    with qc._ledger(game) as led:
        st = qc.load_state()
        g = st.setdefault("games", {}).setdefault(game, {})
        nxt = int(g.get("next_id", 1))
        fid = "%s-%03d" % (game, nxt)
        g["next_id"] = nxt + 1
        write_json(qc.STATE, st)
        ent = qc._entry(led, fid, game)
        ent.update(source="capture", capture=cid, take=cid, first_round=rnd, last_round=rnd,
                   **{k: v for k, v in f.items() if v not in (None, "", [])})
        ent["history"].append({"round": rnd, "source": "capture", "kind": "new", "capture": cid, "by": by,
                               "note": note or ("spot %s of the capture's review" % spot if spot is not None else ""),
                               "at": _now()})
    with _ledger(game) as cl:
        c = cl["captures"][cid]
        c.setdefault("promoted", []).append({"spot": int(spot) if spot is not None else None, "id": fid, "by": by,
                                             "at": _now()})
        c["history"].append({"kind": "promoted", "id": fid, "spot": spot, "by": by, "at": _now()})
    _event("capture_promoted", game, cid, id=fid, spot=spot, by=by, what=str(f["what"])[:300])
    return fid


# --- events --------------------------------------------------------------------------------------
def _event(kind, game, cid, **data):
    """A file in out/qc_site/events/ for the master session, as capture/qc.py's (review "capture")."""
    os.makedirs(qc.EVENTS, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    p = os.path.join(qc.EVENTS, "%s_%s_%s_%s.json" % (stamp, kind, game, cid))
    write_json(p, dict(data, kind=kind, review="capture", game=game, capture=cid, at=_now()))
    return p


# --- text ----------------------------------------------------------------------------------------
def list_text(game=None):
    rows = ["%-12s %-58s %-9s %-7s %-6s %-8s %s" % ("game", "capture", "review", "suggest", "spots", "decision", "location")]
    for g in ([game] if game else games()):
        for cid, e in sorted(load(g)["captures"].items(), key=lambda kv: kv[1].get("finished") or ""):
            r = e.get("review") or {}
            dec = e.get("decision") or {}
            rows.append("%-12s %-58s %-9s %-7s %-6s %-8s %s" % (
                g, cid[:58], r.get("state", ""), r.get("suggest", "") or "", len(r.get("spots") or []) if r.get("spots") is not None else "",
                (dec.get("action") or "") + ("*" if dec and not dec.get("handled") else ""), (e.get("location") or {}).get("title", "")))
    return "\n".join(rows) if len(rows) > 1 else "no captures yet (roots: %s)" % ", ".join(roots())


def cli(a):
    if a.cap_cmd == "watch":
        watch()
    elif a.cap_cmd == "list":
        print(list_text(a.game))
    elif a.cap_cmd == "sync":
        print("%d new" % len(sync()))
    elif a.cap_cmd == "queue":
        enqueue(a.game, a.capture, redo=a.redo, fresh=a.fresh)
        print("%s queued" % a.capture)
    elif a.cap_cmd == "review":
        _set_review(a.game, a.capture, state="running", started_at=_now())
        raise SystemExit(run_one(a.game, a.capture, capture_model=a.model))
    elif a.cap_cmd == "run-one":
        raise SystemExit(run_one(a.game, a.capture))
    elif a.cap_cmd == "prepare":
        print(json.dumps(prepare(a.game, a.capture), indent=1)[:4000])
    elif a.cap_cmd == "prompt":
        print(prompt(a.game, a.capture))
    elif a.cap_cmd == "decide":
        print(json.dumps(decide(a.game, a.capture, a.action, a.reason or "", by=a.by)))
    elif a.cap_cmd == "promote":
        print(promote(a.game, a.capture, spot=a.spot, what=a.what,
                      categories=a.categories.split(",") if a.categories else None, confidence=a.confidence,
                      by=a.by, note=a.note or ""))
    elif a.cap_cmd == "decisions":
        for d in decisions(pending=not a.all):
            print(json.dumps(d))
    elif a.cap_cmd == "handled":
        print(json.dumps(handled(a.game, a.capture, note=a.note or "", by=a.by)))


def add_parser(qs):
    p = qs.add_parser("captures", help="capture QC: the pool's captures, their reviews and decisions (capture/qc_captures.py)")
    cs = p.add_subparsers(dest="cap_cmd", required=True)
    cs.add_parser("watch", help="the capture reviews' daemon, for good (process-host run qc-captures)")
    c = cs.add_parser("list", help="the captures, their review and decision (* not acted on yet)")
    c.add_argument("--game")
    cs.add_parser("sync", help="find new captures under the capture roots (the daemon does it itself)")
    for name, h in (("queue", "queue a capture's review (again)"), ("review", "review one capture now, here"),
                    ("run-one", "one queued review (what the daemon starts)"), ("prepare", "only the CPU tools' prep/"),
                    ("prompt", "print the review's prompt"), ("decide", "Nathan's decision on a capture"),
                    ("promote", "a spot (or a description) into the game's findings ledger"),
                    ("handled", "the pool acted on a capture's decision")):
        c = cs.add_parser(name, help=h)
        c.add_argument("game")
        c.add_argument("capture")
        if name == "queue":
            c.add_argument("--redo", action="store_true")
            c.add_argument("--fresh", action="store_true", help="with --redo: make prep/ again from the take as it is now")
        if name == "review":
            c.add_argument("--model")
        if name == "decide":
            c.add_argument("action", choices=ACTIONS + ("none",))
            c.add_argument("--reason")
        if name in ("decide", "promote", "handled"):
            c.add_argument("--by", default={"handled": "pool"}.get(name, "nathan"))
        if name == "promote":
            c.add_argument("--spot", type=int)
            c.add_argument("--what")
            c.add_argument("--categories", help="comma-separated, from the QC categories")
            c.add_argument("--confidence", type=int, choices=(1, 2, 3))
        if name in ("promote", "handled"):
            c.add_argument("--note")
    c = cs.add_parser("decisions", help="retake and drop decisions the pool has still to act on (JSON lines)")
    c.add_argument("--all", action="store_true", help="the handled ones too")
    return p
