"""The QC loop (docs/QC_LOOP.md): rounds of a game's previews and QC data, reviewed by agents
(headless Claude Code runs, sandboxed on Linux, or any command given) and by Nathan on the QC site;
every finding kept in a per-game ledger across rounds. Game-agnostic: nothing here knows a game.

    capture qc watch                                         the reviewer daemon (process-host run qc-review)
    capture qc site [--port 8765]                            the QC site (process-host run qc-site)
    capture qc run [--max-agents N] [--model M]              reviewers for the queue until it is empty
    capture qc review <game> <round>                         one reviewer for one game now
    capture qc continue <game> <round>                       more passes of a reviewed round's reviewer
    capture qc report <game> <round>                         findings.json: ids, ledger, order, report.md
    capture qc ledger <game>                                 every finding of the game and its status
    capture qc triage <game> <id> --status fixed|open|not_a_fault [--note] [--close]
    capture qc human-import <submission.json>                a site submission into the ledger (the site does it)
    capture qc events [--done FILE ...]                      what the master session has still to handle
    capture qc import                                        earlier rounds (out/qc_out, out/qc_in) into out/qc
    capture qc sandbox-check                                 proves the reviewers' sandbox on this node
    capture qc captures list|queue|review|decide|promote|decisions ...   capture QC (capture/qc_captures.py)
    capture qc enqueue | pull | push | status | config | prompt

A game is in one state at a time: queued (its round is here, waiting for a reviewer), reviewing,
reviewed (findings in, with the master session), failed (the reviewer gave no usable findings).
out/qc/state.json holds them; out/qc/<game>/round-NN/ holds a round: the data (manifest.json, one
folder per take, written there by tools/qc_round.py) and feedback/ (prompt.md, known_findings.json,
findings.json, report.md, human_findings.json, the agent's output); out/qc/<game>/ledger.json holds
every finding of the game; out/qc_site/ holds the site's events/ and Nathan's submissions (human/).
"""
import contextlib
import datetime
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid

from . import config, paths, qc_sandbox
from .util import read_json, write_json

ROOT = os.path.realpath(os.path.join(paths.OUT, "qc"))   # long paths: a reviewer's tools check them
SITE = os.path.realpath(os.path.join(paths.OUT, "qc_site"))   # the QC site's own data: events/, human/
EVENTS = os.path.join(SITE, "events")
HUMAN = os.path.join(SITE, "human")
STATE = os.path.join(ROOT, "state.json")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMPT = os.path.join(REPO, "docs", "qc", "reviewer.md")
# the reviewer's prompt per kind of review: "round" reviews a QC round for faults in the pipeline; a
# production capture's review (a short ranked list of spots for Nathan to look at first) is
# capture/qc_captures.py's, with its own prompt (docs/qc/capture_reviewer.md)
PROMPTS = {"round": PROMPT}
CATEGORIES = ["geometry_continuity", "geometry_accuracy", "lighting_continuity", "lighting_accuracy",
              "npc_continuity", "npc_accuracy",
              "plausibility"]   # game-specific things with no real counterpart (Nathan, 2026-11-25)
# what a reviewer may do: read anything, write its feedback, run the repository's tools through uv
ALLOWED_TOOLS = ["Read", "Glob", "Grep", "Write", "Edit", "Bash(uv run *)", "PowerShell(uv run *)"]
DEFAULTS = {"max_agents": 2, "model": "sonnet", "claude": None, "agent_cmd": None, "allowed_tools": ALLOWED_TOOLS,
            "s3_root": "s3://data-interns/nathan.reilly/transfer-qc", "s3_endpoint": None, "aws": "aws",
            "timeout_min": 240, "max_passes": 6, "sandbox": "auto", "bwrap": None, "watch_poll_s": 30}


def settings(**over):
    s = dict(DEFAULTS, **config.section("qc"))
    s.update({k: v for k, v in over.items() if v is not None})
    return s


def round_name(rnd):
    return "round-%02d" % int(rnd)


def round_dir(game, rnd):
    return os.path.join(ROOT, game, round_name(rnd))


def feedback_dir(game, rnd):
    return os.path.join(round_dir(game, rnd), "feedback")


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


# --- state ------------------------------------------------------------------------------------
@contextlib.contextmanager
def _locked():
    """The state file is changed by `run` and by `pull` in another terminal: one at a time."""
    os.makedirs(ROOT, exist_ok=True)
    lock = STATE + ".lock"
    t0 = time.time()
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.time() - t0 > 30:      # a lock left by a process that died
                os.remove(lock)
                continue
            time.sleep(0.1)
    try:
        yield
    finally:
        os.close(fd)
        os.remove(lock)


def load_state():
    return read_json(STATE) if os.path.exists(STATE) else {"games": {}}


def _update(game, **values):
    with _locked():
        st = load_state()
        g = st.setdefault("games", {}).setdefault(game, {})
        g.update(values)
        write_json(STATE, st)
        return g


def game_state(game):
    return load_state().get("games", {}).get(game, {})


def enqueue(game, rnd, force=False, redo=False):
    """Queues a game's round. redo: the round's feedback so far is moved aside (feedback.tryN) and
    the ids it gave out are given again, so a review done over keeps the game's ids continuous."""
    cur = game_state(game)
    if cur.get("state") == "reviewing" and not force:
        raise SystemExit("%s is being reviewed (round %s); a game is in one state at a time" % (game, cur.get("round")))
    fb = feedback_dir(game, rnd)
    if os.path.exists(os.path.join(fb, "findings.json")):
        if not redo:
            raise SystemExit("%s %s has findings already: --redo to review it again" % (game, round_name(rnd)))
        n = 1
        while os.path.exists("%s.try%d" % (fb, n)):
            n += 1
        os.rename(fb, "%s.try%d" % (fb, n))
        first = (cur.get("first_id") or {}).get(str(int(rnd)))
        if first:
            _update(game, next_id=int(first))
    return _update(game, state="queued", round=int(rnd), kind="round", queued_at=_now(), note=None)


def queue():
    """The games waiting for a reviewer, first in first out."""
    games = load_state().get("games", {})
    return sorted((g for g, v in games.items() if v.get("state") == "queued"), key=lambda g: games[g].get("queued_at", ""))


# --- transfers --------------------------------------------------------------------------------
def _aws(s, *args):
    cmd = [s["aws"]] + list(args) + (["--endpoint-url", s["s3_endpoint"]] if s.get("s3_endpoint") else [])
    print("  $ " + " ".join(cmd))
    subprocess.run(cmd, check=True)


def pull(game, rnd, src=None, keep_s3=False, force=False, **over):
    """A round in: from S3 (deleted there once copied, unless keep_s3) or from a folder."""
    s = settings(**over)
    dest = round_dir(game, rnd)
    os.makedirs(dest, exist_ok=True)
    if src:
        _link_tree(src, dest)
    else:
        uri = "%s/%s/%s/" % (s["s3_root"].rstrip("/"), game, round_name(rnd))
        _aws(s, "s3", "sync", uri, dest, "--only-show-errors")
        if not keep_s3:
            _aws(s, "s3", "rm", uri, "--recursive", "--only-show-errors")
    man = os.path.join(dest, "manifest.json")
    if not os.path.exists(man):
        print("warning: no manifest.json in %s" % dest)
    else:
        commit = read_json(man).get("commit")
        if commit and subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=REPO,
                                     capture_output=True).returncode != 0:
            print("warning: this checkout does not have the round's commit %s: git pull first (its tools)" % commit)
    enqueue(game, rnd, force=force)
    print("%s %s: %d take(s) in %s; queued (position %d)" % (game, round_name(rnd), len(takes(game, rnd)), dest,
                                                               queue().index(game) + 1))


def _link_tree(src, dest):
    """A round's files into dest as hard links where the filesystem allows (no second copy), else copies."""
    def link(a, b):
        try:
            os.link(a, b)
        except OSError:
            shutil.copy2(a, b)
    shutil.copytree(src, dest, dirs_exist_ok=True, copy_function=link)


def push(game, rnd, dest=None, **over):
    """The feedback out: to S3 (or a folder). The game is then in fixes."""
    s = settings(**over)
    src = feedback_dir(game, rnd)
    if not os.path.exists(os.path.join(src, "findings.json")):
        raise SystemExit("no findings in %s: run the review first" % src)
    if dest:
        shutil.copytree(src, os.path.join(dest, game, round_name(rnd), "feedback"), dirs_exist_ok=True)
        where = dest
    else:
        where = "%s/%s/%s/feedback/" % (s["s3_root"].rstrip("/"), game, round_name(rnd))
        _aws(s, "s3", "sync", src, where, "--only-show-errors")     # work/ too: the findings' evidence
    _update(game, state="fixes", pushed_at=_now())
    f = read_json(os.path.join(src, "findings.json"))
    print("%s %s feedback at %s: %s" % (game, round_name(rnd), where, summary(f)))


# --- the reviewer -----------------------------------------------------------------------------
def _claude(s):
    if s.get("claude"):
        return s["claude"]
    found = shutil.which("claude")
    if found:
        return found
    for name in ("claude.exe", "claude"):
        p = os.path.join(os.path.expanduser("~"), ".local", "bin", name)
        if os.path.exists(p):
            return p
    raise SystemExit("no claude command found: set it with capture qc config --claude PATH")


def _agent_env(game, rnd):
    env = dict(os.environ, QC_GAME=game, QC_ROUND=str(int(rnd)), QC_ROUND_DIR=round_dir(game, rnd),
               QC_FEEDBACK_DIR=feedback_dir(game, rnd))
    uv = shutil.which("uv")
    local_bin = os.path.join(os.path.expanduser("~"), ".local", "bin")
    if not uv and os.path.isdir(local_bin):      # the reviewer runs tools with `uv run`
        env["PATH"] = local_bin + os.pathsep + env.get("PATH", "")
    py = os.path.join(os.path.expanduser("~"), ".local", "share", "uv", "python")
    if sys.platform == "win32" and "UV_PYTHON_INSTALL_DIR" not in env and os.path.isdir(py):
        env["UV_PYTHON_INSTALL_DIR"] = py         # as capture.ps1 does on this kind of machine
    return env


def agent_command(game, rnd, s, resume=None, session_id=None):
    """The reviewer's command; resume: a claude session to continue (a further pass); session_id:
    the id a first pass is given, so it can be resumed even when the process was killed."""
    if s.get("agent_cmd"):
        if sys.platform != "win32":
            return shlex.split(s["agent_cmd"])
        # Windows paths keep their backslashes (posix=False), which leaves the quotes on: drop them
        return [t[1:-1] if len(t) > 1 and t[0] == t[-1] == '"' else t for t in shlex.split(s["agent_cmd"], posix=False)]
    return ([_claude(s), "-p", "--model", s["model"], "--output-format", "json", "--strict-mcp-config",
             "--add-dir", round_dir(game, rnd)] + (["--resume", resume] if resume else []) +
            (["--session-id", session_id] if session_id and not resume else []) +
            ["--allowedTools"] + list(s["allowed_tools"]))


def _listing(d):
    """The round's takes and what each holds, for the prompt."""
    lines = []
    for t in sorted(os.listdir(d)):
        p = os.path.join(d, t)
        if not os.path.isdir(p) or t.startswith("feedback"):
            continue
        counts = {}
        for root, _, files in os.walk(p):
            for f in files:
                ext = os.path.splitext(f)[1].lower() or "(none)"
                counts[ext] = counts.get(ext, 0) + 1
        top = sorted(os.listdir(p))
        lines.append("    - %s: %s; top level: %s" % (
            t, ", ".join("%d %s" % (n, e) for e, n in sorted(counts.items())), ", ".join(top[:25]) + (" ..." if len(top) > 25 else "")))
    return "\n".join(lines) or "(no take folders)"


def _previous(game, rnd):
    """The game's open findings from its ledger, written for this round as known_findings.json."""
    known = known_findings(game, rnd)
    path = os.path.join(feedback_dir(game, rnd), "known_findings.json")
    if not known:
        return "  - none: no finding of this game is open"
    unknown = [k["id"] for k in known if k["status"] == "unknown"]
    return ("  - `%s`: %d findings still open from earlier rounds (%s), each with its history, Nathan's verdict and "
            "comment where he gave one, and the capturing session's triage note.%s" % (
                path, len(known), ", ".join(k["id"] for k in known),
                " Of these, %s were not acknowledged by the last reviewer (status unknown): check them first." %
                ", ".join(unknown) if unknown else ""))


def prompt(game, rnd, s=None, kind="round"):
    s = s or settings()
    d = round_dir(game, rnd)
    man = os.path.join(d, "manifest.json")
    values = {
        "game": game, "round": str(int(rnd)), "round_name": round_name(rnd), "repo": REPO, "round_dir": d,
        "feedback_dir": feedback_dir(game, rnd), "work_dir": os.path.join(feedback_dir(game, rnd), "work"),
        "model": s.get("model") or "", "takes": _listing(d), "previous": _previous(game, rnd),
        "manifest": json.dumps(read_json(man), indent=1) if os.path.exists(man) else "(no manifest.json was sent)",
        "categories": ", ".join(CATEGORIES),
    }
    text = open(PROMPTS[kind], encoding="utf-8").read()
    for k, v in values.items():
        text = text.replace("{{%s}}" % k, v)
    return text


CONTINUE = """Your review of {game}, round {round}, is not finished. findings.json does not yet show these as
done (a take missing from coverage, "not checked", or only a sheet, a strip or metrics, or flagged
poses, cameras or full-size frames not opened; or earlier findings from known_findings.json neither
reported again with previous_id nor listed under gone):
{gaps}
{resumed}Continue now. For each of them do the least the review covers (the evidence tool's output, the
strips, full frames at the first, middle and last clip frames and wherever a metric points, ten
sweep poses, every person followed), add what you find to findings.json, and set coverage[category]
[take] to what you did; and account for each earlier finding listed (previous_id or gone). Keep
findings.json written as you go. Do not stop until every take is covered in every category; this is
pass {n} of at most {max}."""


def _launch(game, rnd, s, text, n, resume=None):
    """One reviewer process: pass n (1: the prompt; 2 on: CONTINUE in the same claude session)."""
    fb = feedback_dir(game, rnd)
    out_path = os.path.join(fb, "agent_output.json" if n == 1 else "agent_output_pass%d.json" % n)
    out = open(out_path, "wb")
    err = open(os.path.join(fb, "agent_stderr.log"), "ab")
    session_id = None
    if not resume and not s.get("agent_cmd"):
        session_id = str(uuid.uuid4())
        _update(game, session_id=session_id)
    cmd = agent_command(game, rnd, s, resume=resume, session_id=session_id)
    env = _agent_env(game, rnd)
    sandboxed = qc_sandbox.enabled(s, cmd_is_claude=not s.get("agent_cmd"))
    if sandboxed:
        cmd, env = qc_sandbox.wrap(cmd, env, round_dir=round_dir(game, rnd), feedback_dir=fb,
                                   sbx=qc_sandbox.sandbox_dir(ROOT, game, rnd), s=s)
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=out, stderr=err, cwd=REPO, env=env)
    p.stdin.write(text.encode("utf-8"))
    p.stdin.close()
    _update(game, state="reviewing", passes=n)
    print("%s %s: reviewer pass %d started (%s%s, pid %d)" % (game, round_name(rnd), n,
                                                               s.get("model") if not s.get("agent_cmd") else cmd[0],
                                                               ", sandboxed" if sandboxed else "", p.pid), flush=True)
    return {"p": p, "rnd": rnd, "t0": time.time(), "out": out, "err": err, "out_path": out_path, "pass": n,
            "session": resume or session_id}


def start(game, rnd, s):
    fb = feedback_dir(game, rnd)
    os.makedirs(os.path.join(fb, "work"), exist_ok=True)
    # the open findings this reviewer is asked about: the ledger as it is now, kept with the round
    write_json(os.path.join(fb, "known_findings.json"), {"game": game, "round": int(rnd), "at": _now(),
                                                          "findings": known_findings(game, rnd)})
    text = prompt(game, rnd, s)
    with open(os.path.join(fb, "prompt.md"), "w", encoding="utf-8") as f:
        f.write(text)
    _update(game, started_at=_now(), model=s.get("model"))
    return _launch(game, rnd, s, text, 1)


UNACK = "earlier findings, neither reported again (previous_id) nor listed under gone"


def gaps(game, rnd):
    """What the reviewer still owes: {category: [takes]}, and under UNACK the earlier findings it has
    not accounted for; None without findings."""
    f = os.path.join(feedback_dir(game, rnd), "findings.json")
    try:
        data = read_json(f)
    except (OSError, ValueError):
        return None
    g = uncovered(data, takes(game, rnd))
    un = unacknowledged(game, rnd, data)
    if un:
        g[UNACK] = un
    return g


def next_pass(game, r, s):
    """Another pass of the same reviewer while its coverage has gaps (claude only: it resumes the
    session), up to max_passes; None when the review is done."""
    if s.get("agent_cmd") or r["pass"] >= int(s.get("max_passes") or 1):
        return None
    g = gaps(game, r["rnd"])
    if not g and not r.get("interrupted"):
        return None
    session = r.get("session")
    if not session:
        try:
            session = read_json(r["out_path"]).get("session_id")
        except (OSError, ValueError):
            session = None
    if not session:
        session = game_state(game).get("session_id")
    if not session:
        return None
    resumed = ("Your review was interrupted (the machine it runs on restarted); findings.json holds what you wrote "
               "before. " if r.get("interrupted") else "")
    text = CONTINUE.format(game=game, round=int(r["rnd"]), n=r["pass"] + 1, max=s["max_passes"], resumed=resumed,
                           gaps="\n".join("- %s: %s" % (c, ", ".join(t)) for c, t in (g or {}).items())
                           or "- (nothing listed yet: finish the review as the prompt asks)")
    nxt = _launch(game, r["rnd"], s, text, r["pass"] + 1, resume=session)
    nxt["t0"] = r["t0"]          # timeout_min counts from the first pass
    return nxt


def finish(game, rnd, code):
    f = os.path.join(feedback_dir(game, rnd), "findings.json")
    if not os.path.exists(f):
        _update(game, state="failed", finished_at=_now(), note="the reviewer wrote no findings.json (exit %s)" % code)
        print("%s %s: FAILED, no findings.json (exit %s); see %s" % (game, round_name(rnd), code, feedback_dir(game, rnd)))
        write_event("review_failed", game, rnd, note="no findings.json (exit %s)" % code)
        return None
    try:
        data = report(game, rnd)
    except (ValueError, KeyError) as e:
        _update(game, state="failed", finished_at=_now(), note="findings.json unusable: %s" % e)
        print("%s %s: FAILED, findings.json unusable: %s" % (game, round_name(rnd), e))
        write_event("review_failed", game, rnd, note="findings.json unusable: %s" % e)
        return None
    note = summary(data) + ("; %d problems, see report.md" % len(data["problems"]) if data.get("problems") else "")
    _update(game, state="reviewed", finished_at=_now(), note=note)
    print("%s %s: reviewed, %s" % (game, round_name(rnd), note), flush=True)
    write_event("review_done", game, rnd, summary=summary(data), problems=len(data.get("problems") or []),
                carried=[c["id"] for c in data.get("carried", [])])
    return data


def run(**over):
    """Reviewers for the queue, first in first out, at most max_agents at once. Games queued while it
    runs (a pull in another terminal) are picked up; it returns when the queue is empty and every
    reviewer has finished."""
    s = settings(**over)
    n = max(1, int(s["max_agents"]))
    running = {}
    while True:
        for g, r in list(running.items()):
            done = _poll(g, r, s)
            if done is not None:
                if done is True:
                    del running[g]
                else:
                    running[g] = done
        waiting = [g for g in queue() if g not in running]
        while waiting and len(running) < n:
            g = waiting.pop(0)
            running[g] = start(g, game_state(g)["round"], s)
        if not running and not waiting:
            break
        time.sleep(5)
    print(status_text())


def _poll(game, r, s):
    """None while the reviewer runs; its next pass when it stopped short; True once finished."""
    p = r["p"]
    late = time.time() - r["t0"] > float(s["timeout_min"]) * 60
    if p.poll() is None and late:
        p.kill()
        p.wait()
    if p.poll() is None:
        return None
    r["out"].close()
    r["err"].close()
    nxt = None if late else next_pass(game, r, s)
    if nxt:
        return nxt
    finish(game, r["rnd"], p.returncode)
    return True


def review(game, rnd, **over):
    s = settings(**over)
    r = start(game, rnd, s)
    while True:
        r["p"].wait()
        done = _poll(game, r, s)
        if done is True:
            return
        r = done


def resume(game, rnd, **over):
    """More passes of a reviewed round's reviewer while its coverage has gaps, as `run` gives by itself:
    its Claude session resumed with what is left, up to max_passes. For a review whose gaps were
    found by a later rule, or that hit the timeout."""
    s = settings(**over)
    st = game_state(game)
    if int(st.get("round") or 0) != int(rnd) or st.get("state") != "reviewed":
        raise SystemExit("%s %s is not a reviewed round here (state %s, round %s)"
                         % (game, round_name(rnd), st.get("state"), st.get("round")))
    n = int(st.get("passes") or 1)
    fb = feedback_dir(game, rnd)
    r = {"rnd": int(rnd), "pass": n, "t0": time.time(),
         "out_path": os.path.join(fb, "agent_output.json" if n == 1 else "agent_output_pass%d.json" % n)}
    r = next_pass(game, r, s)
    if r is None:
        print("%s %s: nothing to continue (coverage complete, pass %d of %s, or not a Claude reviewer)"
              % (game, round_name(rnd), n, s.get("max_passes")))
        return
    while True:
        r["p"].wait()
        done = _poll(game, r, s)
        if done is True:
            return
        r = done


# --- findings ---------------------------------------------------------------------------------
def _extent(f):
    return max(1, len(f.get("cameras") or [])) * max(1, len(f.get("clip_frames") or []))


def takes(game, rnd):
    d = round_dir(game, rnd)
    return [t for t in sorted(os.listdir(d)) if os.path.isdir(os.path.join(d, t)) and not t.startswith("feedback")]


def uncovered(data, take_names):
    """The categories whose coverage note names neither every take nor "all takes", or says a take
    was only partly looked at: a review that stopped short."""
    cov = data.get("coverage") or {}
    out = {}
    for c in CATEGORIES:
        v = cov.get(c)
        if isinstance(v, dict):          # {take: what was done}: a take missing, "not checked" or thin is a gap
            missing = [t for t in take_names if not _done(v.get(t))]
        else:                            # free text: every take named, or "all takes"
            text = str(v or "")
            if "all takes" in text.lower() or "every take" in text.lower():
                continue
            missing = [t for t in take_names if t not in text]
        if missing:
            out[c] = missing
    return out


NOT_DONE = ("not checked", "not examined", "not done", "skipped", "todo", "to do", "none", "n/a")
# a note saying the take was only partly looked at, short of the prompt's minimum: a sheet, a strip or
# metrics alone, something not checked, flagged poses, cameras or full-size frames not opened. "Other
# poses not opened" is not thin: a sweep's minimum is ten poses and the flagged ones. (2026-11-25: 44 of
# the 360 notes of the first ten rounds were thin, 6 of 36 in GTA V's round 2, none in RDR2's round 1.)
THIN = re.compile(r"\b(?:sheets?|strips?|metrics|logs?)\s+only\b"
                  r"|\bonly\s+(?:the|a)\s+(?:\w+\s+)?(?:sheet|strip|metrics)\b"
                  r"|\bnot (?:checked|examined)\b"
                  r"|\bnot opened at full size|\bfull(?:[- ]size)? frames not opened"
                  r"|\bflagged poses?\b[^;.]*\bnot opened"
                  r"|\b(?:cameras?|moving|temporal_?\d+|near_\w+)\b[^;.]{0,30}\bnot opened"
                  # "did not open full-size frames", "did not open the other flagged poses" (cyberpunk round 15,
                  # 2026-12-07: a 72-second review saying so in all 42 of its notes went unresumed); "did not open
                  # the other poses" is not thin, as above
                  r"|\bdid(?:n't| not)\s+open\b(?!\s+(?:the\s+)?other\s+poses\b)", re.I)


def _done(note):
    note = str(note or "").strip()
    return bool(note) and not note.lower().startswith(NOT_DONE) and not THIN.search(note)


def validate(data, take_names=()):
    problems = []
    for c, missing in uncovered(data, take_names).items():
        problems.append("coverage of %s leaves %d of %d takes unnamed, not checked or thin: %s"
                        % (c, len(missing), len(take_names), ", ".join(missing)))
    for i, f in enumerate(data.get("findings", [])):
        bad = [c for c in f.get("categories", []) if c not in CATEGORIES]
        if not f.get("categories") or bad:
            problems.append("finding %d: categories %s (allowed: %s)" % (i, f.get("categories"), ", ".join(CATEGORIES)))
        if f.get("confidence") not in (1, 2, 3):
            problems.append("finding %d: confidence %r (1, 2 or 3)" % (i, f.get("confidence")))
        if not f.get("what"):
            problems.append("finding %d: no 'what'" % i)
    return problems


def report(game, rnd):
    """Gives each finding its id (kept across the game's rounds), accounts for every earlier finding the
    reviewer was asked about (reported again, gone, or carried forward as unknown), updates the game's
    ledger, sorts the findings by confidence and then by how much of the take they touch, and writes
    report.md beside findings.json. Running it again for the same round gives the same result."""
    path = os.path.join(feedback_dir(game, rnd), "findings.json")
    data = read_json(path)
    if not isinstance(data.get("findings"), list):
        raise ValueError("no 'findings' list")
    extra = []
    with _locked():
        st = load_state()
        g = st.setdefault("games", {}).setdefault(game, {})
        nxt = int(g.get("next_id", 1))
        g.setdefault("first_id", {}).setdefault(str(int(rnd)), nxt)   # where this round's new ids start
        led = load_ledger(game)
        closed = {i for i, e in led["findings"].items() if e.get("status") in CLOSED}
        used = set()
        for f in data["findings"]:
            if not f.get("id"):
                prev = f.get("previous_id")
                if prev and prev in closed:
                    # an earlier finding already closed (gone, or done by Nathan) seen again: a new
                    # instance of the fault, linked to the old one
                    f["id"], f["status"], f["same_as"] = "%s-%03d" % (game, nxt), "new", prev
                    nxt += 1
                elif prev and prev not in used and (prev in led["findings"] or not led["findings"]):
                    f["id"], f["status"] = prev, "still present"
                else:
                    if prev and prev not in used and led["findings"]:
                        extra.append("finding '%s' gives previous_id %s, which is not a finding of %s"
                                     % (f.get("what", "")[:60], prev, game))
                    f["id"], f["status"] = "%s-%03d" % (game, nxt), "new"
                    nxt += 1
            elif f["id"] in used:            # an earlier finding reported again at a second place
                f["same_as"], f["id"], f["status"] = f["id"], "%s-%03d" % (game, nxt), "new"
                nxt += 1
            if f.get("previous_id") and f["id"] != f["previous_id"]:
                f["same_as"] = f["previous_id"]
            used.add(f["id"])
        g["next_id"] = nxt
        write_json(STATE, st)
    # the earlier findings the reviewer was asked about: each reported again, listed as gone, or carried
    un = unacknowledged(game, rnd, data)
    data["carried"] = [{"id": i, "status": "unknown",
                        "note": "not acknowledged by the %s reviewer; carried forward for the next one" % round_name(rnd)}
                       for i in un]
    if un:
        extra.append("%d earlier findings neither reported again nor listed as gone: %s (carried forward as unknown)"
                     % (len(un), ", ".join(un)))
    _ledger_round(game, rnd, data)
    data["findings"].sort(key=lambda f: (-int(f.get("confidence") or 0), -_extent(f)))
    data.update(game=game, round=int(rnd), problems=validate(data, takes(game, rnd)) + extra)
    write_json(path, data)
    with open(os.path.join(feedback_dir(game, rnd), "report.md"), "w", encoding="utf-8") as fh:
        fh.write(report_md(data, load_ledger(game)))
    return data


# --- the ledger: every finding of a game across its rounds -------------------------------------
# A finding is open while reviewers report it again (previous_id) and closed when a reviewer lists it
# under gone or Nathan marks it done (Nathan, 2026-12-02). One a reviewer neither reports again nor
# lists as gone is carried forward with status unknown, for the next reviewer to check. A closed
# finding seen again comes back as a new finding, same_as the old one. Nathan's verdicts (agree,
# disagree, can't tell) and the master session's triage notes inform; they do not close (triage can,
# with --close, for something by design).
CLOSED = ("gone", "done")
LIVE = ("open", "unknown")
VERDICTS = ("agree", "disagree", "unsure")
TRIAGE = ("fixed", "open", "not_a_fault")


def ledger_path(game):
    return os.path.join(ROOT, game, "ledger.json")


def load_ledger(game):
    p = ledger_path(game)
    return read_json(p) if os.path.exists(p) else {"game": game, "findings": {}}


@contextlib.contextmanager
def _ledger(game):
    """The game's ledger, read and written under the state lock."""
    with _locked():
        led = load_ledger(game)
        yield led
        for e in led["findings"].values():
            e["status"] = _status(e)
        write_json(ledger_path(game), led)


def _status(e):
    """open, unknown, gone or done, from the entry's history: done (Nathan, or a triage close) and gone
    stick unless reopened; otherwise the latest reviewer outcome."""
    closed, live = None, "open"
    for ev in e.get("history", []):
        k = ev.get("kind")
        if k in ("done", "close"):
            closed = "done"
        elif k == "gone" and closed is None:
            closed = "gone"
        elif k == "reopen":
            closed, live = None, "open"
        elif k in ("new", "still_present"):
            live = "open"
        elif k == "unknown":
            live = "unknown"
    return closed or live


def _entry(led, fid, game):
    return led["findings"].setdefault(fid, {"id": fid, "game": game, "history": []})


FIELDS = ("categories", "confidence", "take", "cameras", "clip_frames", "game_times", "what", "suspected_cause")


def _ledger_round(game, rnd, data):
    """This round's reviewer outcomes into the ledger (its earlier outcomes for the round replaced)."""
    rnd = int(rnd)
    with _ledger(game) as led:
        for e in led["findings"].values():
            e["history"] = [h for h in e["history"] if not (h.get("round") == rnd and h.get("source") == "agent")]
        for f in data["findings"]:
            e = _entry(led, f["id"], game)
            e.setdefault("source", "agent")
            e.setdefault("first_round", rnd)
            e["last_round"] = max(int(e.get("last_round") or 0), rnd)
            e.update({k: f[k] for k in FIELDS if f.get(k) is not None})
            if f.get("same_as"):
                e["same_as"] = f["same_as"]
            e["history"].append({"round": rnd, "source": "agent", "kind": "new" if f.get("status") == "new" else "still_present",
                                 "at": _now()})
        for gn in data.get("gone", []):
            fid = gn.get("previous_id")
            if fid in led["findings"]:
                led["findings"][fid]["history"].append({"round": rnd, "source": "agent", "kind": "gone",
                                                        "note": gn.get("why", ""), "at": _now()})
        for c in data.get("carried", []):
            if c["id"] in led["findings"]:
                led["findings"][c["id"]]["history"].append({"round": rnd, "source": "agent", "kind": "unknown",
                                                            "note": c["note"], "at": _now()})


def known_findings(game, rnd):
    """The findings a reviewer of this round is asked about: every open or unknown finding first seen
    in an earlier round (Nathan's own included), with what is known of it."""
    out = []
    for fid, e in sorted(load_ledger(game)["findings"].items()):
        if _status(e) not in LIVE or int(e.get("first_round") or 0) >= int(rnd):
            continue
        k = {"id": fid, "status": _status(e), "source": e.get("source", "agent"),
             "first_round": e.get("first_round"), "last_round": e.get("last_round")}
        k.update({f: e[f] for f in FIELDS + ("same_as",) if e.get(f) is not None})
        if e.get("verdict"):
            k["nathan"] = e["verdict"]
        if e.get("triage"):
            k["triage"] = e["triage"]
        k["history"] = [{x: h[x] for x in ("round", "source", "kind", "note") if h.get(x) is not None}
                        for h in e.get("history", [])][-6:]
        out.append(k)
    return out


def unacknowledged(game, rnd, data):
    """Ids of the earlier findings the reviewer was asked about (known_findings.json) that findings.json
    neither reports again nor lists as gone, and that are still live in the ledger."""
    p = os.path.join(feedback_dir(game, rnd), "known_findings.json")
    if not os.path.exists(p):
        return []
    asked = [k["id"] for k in read_json(p).get("findings", [])]
    said = {f.get("previous_id") for f in data.get("findings", [])} | {f.get("id") for f in data.get("findings", [])
                                                                       if f.get("status") == "still present"}
    said |= {g.get("previous_id") for g in data.get("gone", [])}
    led = load_ledger(game)["findings"]
    return [i for i in asked if i not in said and _status(led.get(i, {"history": []})) in LIVE]


def triage(game, fid, status, note="", rnd=None, commit=None, close=False):
    """The master session's triage of one finding, into the ledger: fixed, open or not_a_fault, with a
    note; close only for something by design (it closes the finding as done)."""
    if status not in TRIAGE:
        raise SystemExit("status must be one of %s" % ", ".join(TRIAGE))
    with _ledger(game) as led:
        if fid not in led["findings"]:
            raise SystemExit("%s is not a finding of %s (capture qc ledger %s)" % (fid, game, game))
        e = led["findings"][fid]
        t = {"status": status, "note": note, "round": int(rnd) if rnd else e.get("last_round"), "at": _now()}
        if commit:
            t["commit"] = commit
        e["triage"] = t
        e["history"].append(dict(t, source="triage", kind="close" if close else "triage_" + status))
    return t


def human_import(path):
    """One submission from the QC site (out/qc_site/human/<game>/round-NN/<stamp>.json) into the ledger:
    Nathan's verdicts on findings, findings he marks done, and his new findings (given ids from the
    game's counter). Returns {"ids": [new ids], "applied": n}. Raises ValueError on a bad submission."""
    sub_ = read_json(path)
    game, rnd = sub_.get("game"), int(sub_.get("round") or 0)
    if not game or not os.path.isdir(round_dir(game, rnd)):
        raise ValueError("no round %s of %s here" % (rnd, game))
    take_names = set(takes(game, rnd))
    new_ids, applied = [], 0
    with _ledger(game) as led:
        for v in sub_.get("verdicts", []):
            fid = v.get("id")
            if fid not in led["findings"]:
                raise ValueError("%s is not a finding of %s" % (fid, game))
            e = led["findings"][fid]
            verdict = v.get("verdict") or None
            if verdict and verdict not in VERDICTS:
                raise ValueError("verdict must be one of %s" % ", ".join(VERDICTS))
            if verdict or v.get("comment"):
                e["verdict"] = {"verdict": verdict, "comment": v.get("comment", ""), "round": rnd, "at": _now()}
                e["history"].append({"round": rnd, "source": "human", "kind": "verdict", "verdict": verdict,
                                     "note": v.get("comment", ""), "at": _now()})
                applied += 1
            if v.get("done"):
                e["history"].append({"round": rnd, "source": "human", "kind": "done", "note": v.get("comment", ""),
                                     "at": _now()})
                applied += 1
            if v.get("reopen"):
                e["history"].append({"round": rnd, "source": "human", "kind": "reopen", "note": v.get("comment", ""),
                                     "at": _now()})
                applied += 1
        for f in sub_.get("new_findings", []):
            cats = f.get("categories") or []
            if not cats or any(c not in CATEGORIES for c in cats):
                raise ValueError("a new finding's categories must be some of %s" % ", ".join(CATEGORIES))
            if not str(f.get("what", "")).strip():
                raise ValueError("a new finding needs a description")
            if f.get("take") and f["take"] not in take_names:
                raise ValueError("%s is not a take of %s %s" % (f["take"], game, round_name(rnd)))
            with_id = None
            st = load_state()
            g = st.setdefault("games", {}).setdefault(game, {})
            nxt = int(g.get("next_id", 1))
            with_id = "%s-%03d" % (game, nxt)
            g["next_id"] = nxt + 1
            write_json(STATE, st)
            e = _entry(led, with_id, game)
            e.update(source="human", first_round=rnd, last_round=rnd,
                     **{k: f[k] for k in FIELDS if f.get(k) not in (None, "", [])})
            e["confidence"] = int(f.get("confidence") or 2)
            e["history"].append({"round": rnd, "source": "human", "kind": "new", "at": _now()})
            new_ids.append(with_id)
            hf = os.path.join(feedback_dir(game, rnd), "human_findings.json")
            have = read_json(hf) if os.path.exists(hf) else {"game": game, "round": rnd, "findings": []}
            have["findings"].append(dict({k: e[k] for k in ("id",) + FIELDS if e.get(k) is not None}, source="human",
                                         submitted=os.path.basename(path)))
            write_json(hf, have)
            applied += 1
    write_event("human_submit", game, rnd, file=path, new_ids=new_ids, applied=applied,
                note=str(sub_.get("note", ""))[:2000])
    return {"ids": new_ids, "applied": applied}


def ledger_text(game):
    led = load_ledger(game)["findings"]
    if not led:
        return "%s: no findings yet" % game
    rows = ["%-16s %-8s %-6s %-9s %-9s %-11s %s" % ("id", "status", "conf", "rounds", "nathan", "triage", "what")]
    for fid, e in sorted(led.items(), key=lambda kv: kv[0]):
        rows.append("%-16s %-8s %-6s %-9s %-9s %-11s %s" % (
            fid, _status(e), e.get("confidence", ""), "%s-%s" % (e.get("first_round", "?"), e.get("last_round", "?")),
            ((e.get("verdict") or {}).get("verdict") or "")[:9], ((e.get("triage") or {}).get("status") or "")[:11],
            str(e.get("what", ""))[:90]))
    return "\n".join(rows)


# --- events: what the master session has to handle ---------------------------------------------
def write_event(kind, game, rnd, **data):
    """A file in out/qc_site/events/ for the master session (docs/QC_LOOP.md): review_done,
    review_failed, human_submit. Handled ones get a .done file beside them."""
    os.makedirs(EVENTS, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    p = os.path.join(EVENTS, "%s_%s_%s_%s.json" % (stamp, kind, game, round_name(rnd)))
    write_json(p, dict(data, kind=kind, review="round", game=game, round=int(rnd), at=_now()))
    return p


def pending_events():
    if not os.path.isdir(EVENTS):
        return []
    return sorted(os.path.join(EVENTS, n) for n in os.listdir(EVENTS)
                  if n.endswith(".json") and not os.path.exists(os.path.join(EVENTS, n + ".done")))


def mark_done(path, note=""):
    if not os.path.isabs(path) and not os.path.exists(path):
        path = os.path.join(EVENTS, os.path.basename(path))     # a bare event name: the events folder's
    if not os.path.exists(path):
        raise SystemExit("no such event: %s" % path)
    with open(path + ".done", "w", encoding="utf-8") as f:
        f.write((note or _now()) + "\n")


def summary(data):
    fs = data.get("findings", [])
    by = {c: sum(1 for f in fs if f.get("confidence") == c) for c in (3, 2, 1)}
    return "%d findings (confidence 3: %d, 2: %d, 1: %d), %d gone, %d requests" % (
        len(fs), by[3], by[2], by[1], len(data.get("gone", [])), len(data.get("requests", [])))


def _finding_md(f, led=None):
    where = ", ".join(x for x in [
        "take %s" % f["take"] if f.get("take") else "",
        "cameras %s" % ", ".join(map(str, f["cameras"])) if f.get("cameras") else "",
        "clip frames %s" % ", ".join(map(str, f["clip_frames"])) if f.get("clip_frames") else "",
        "game times %s" % ", ".join(map(str, f["game_times"])) if f.get("game_times") else ""] if x)
    status = f.get("status", "new") + (", the same fault as %s elsewhere" % f["same_as"] if f.get("same_as") else "")
    lines = ["### %s (confidence %s, %s)" % (f.get("id"), f.get("confidence"), status),
             "", "Categories: %s. %s" % (", ".join(f.get("categories", [])), where), "", f.get("what", "")]
    ev = f.get("evidence") or {}
    for img in ev.get("images", []):
        lines.append("- image: `%s`" % img)
    for run_ in ev.get("tool_runs", []):
        lines.append("- tool: `%s` -> %s" % (run_.get("command", ""), str(run_.get("output", "")).strip()[:600]))
    if ev.get("numbers"):
        lines.append("- numbers: %s" % ev["numbers"])
    if f.get("suspected_cause"):
        lines.append("- suspected cause: %s" % f["suspected_cause"])
    e = (led or {}).get(f.get("id")) or {}
    if e.get("verdict"):
        v = e["verdict"]
        lines.append("- Nathan (round %s): %s%s" % (v.get("round"), v.get("verdict") or "comment",
                                                   ": " + v["comment"] if v.get("comment") else ""))
    if e.get("triage"):
        t = e["triage"]
        lines.append("- triage (round %s): %s%s" % (t.get("round"), t.get("status"), ": " + t["note"] if t.get("note") else ""))
    if e and _status(e) in CLOSED:
        lines.append("- ledger: %s" % _status(e))
    return "\n".join(lines) + "\n"


def report_md(data, ledger=None):
    fs = data.get("findings", [])
    led = (ledger or {}).get("findings", {})
    out = ["# QC %s, round %s" % (data.get("game"), data.get("round")), "",
           "Reviewer: %s. %s." % (data.get("reviewer", {}).get("model", "?") if isinstance(data.get("reviewer"), dict) else "?",
                                  summary(data)), "",
           "| category | confidence 3 | 2 | 1 |", "|---|---|---|---|"]
    for c in CATEGORIES:
        mine = [f for f in fs if c in f.get("categories", [])]
        out.append("| %s | %d | %d | %d |" % (c, *[sum(1 for f in mine if f.get("confidence") == k) for k in (3, 2, 1)]))
    if data.get("problems"):
        out += ["", "Problems with this file: " + "; ".join(data["problems"])]
    for c in CATEGORIES:
        mine = [f for f in fs if c in f.get("categories", [])]
        out += ["", "## %s (%d)" % (c, len(mine)), ""]
        out += [_finding_md(f, led) for f in mine] or ["None found.\n"]
    out += ["", "## Carried forward: earlier findings this reviewer did not acknowledge", ""]
    out += ["- %s (status unknown): %s" % (c["id"], str((led.get(c["id"]) or {}).get("what", ""))[:200])
            for c in data.get("carried", [])] or ["None."]
    out += ["", "## Gone since the last round", ""]
    out += ["- %s: %s" % (g.get("previous_id"), g.get("why", "")) for g in data.get("gone", [])] or ["None."]
    out += ["", "## Requests: tools and data the reviewer wished for", ""]
    out += ["- (%s) %s: %s" % (r.get("kind", "?"), r.get("what", ""), r.get("why", "")) for r in data.get("requests", [])] or ["None."]
    cov = data.get("coverage")
    if cov:
        out += ["", "## Coverage", ""]
        for c in CATEGORIES:
            v = cov.get(c)
            if isinstance(v, dict):
                out += ["**%s**" % c, ""] + ["- %s: %s" % (t, d) for t, d in v.items()] + [""]
            elif v:
                out += ["**%s**: %s" % (c, v), ""]
    return "\n".join(out) + "\n"


# --- status -----------------------------------------------------------------------------------
def status_text():
    games = load_state().get("games", {})
    if not games:
        return "no game in the QC loop yet"
    q = queue()
    rows = ["%-10s %-10s %-9s %s" % ("game", "state", "round", "note")]
    for g, v in sorted(games.items()):
        state = v.get("state", "?") + (" #%d" % (q.index(g) + 1) if g in q else "")
        rows.append("%-10s %-10s %-9s %s" % (g, state, round_name(v["round"]) if v.get("round") else "-", v.get("note") or ""))
    return "\n".join(rows)


# --- the reviewer daemon -----------------------------------------------------------------------
def watch(fixers=None, **over):
    """Reviewers for every queued round, for good (process-host run qc-review): `run`, never returning.
    On SIGTERM (process-host moving to a new job) it stops its reviewers and exits 143, leaving their
    games "reviewing"; when started again it resumes each such review in the same Claude session
    (its id was given at the first pass), or reviews the round again if that cannot be done.
    fixers: the QC host's fixer slots (capture/qc_fix.py Fixers), ticked in the same loop."""
    s = settings(**over)
    n = max(1, int(s["max_agents"]))
    stop = {"now": False}

    def on_signal(signum, frame):
        stop["now"] = True
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    running = {}
    for g, v in load_state().get("games", {}).items():
        if v.get("state") != "reviewing":
            continue
        rnd = int(v["round"])
        r = {"rnd": rnd, "pass": int(v.get("passes") or 1), "t0": time.time(), "session": v.get("session_id"),
             "out_path": os.path.join(feedback_dir(g, rnd), "agent_output.json"), "interrupted": True}
        nxt = next_pass(g, r, s) if r["pass"] < int(s.get("max_passes") or 1) else None
        if nxt:
            running[g] = nxt
            print("%s %s: interrupted review resumed (pass %d)" % (g, round_name(rnd), nxt["pass"]), flush=True)
        else:
            print("%s %s: interrupted review cannot be resumed; reviewing the round again" % (g, round_name(rnd)), flush=True)
            enqueue(g, rnd, force=True, redo=os.path.exists(os.path.join(feedback_dir(g, rnd), "findings.json")))
    print("qc watch: up to %d reviewers; polling every %ss" % (n, s["watch_poll_s"]), flush=True)
    last = 0.0
    while not stop["now"]:
        for g, r in list(running.items()):
            done = _poll(g, r, s)
            if done is True:
                del running[g]
            elif done is not None:
                running[g] = done
        waiting = [g for g in queue() if g not in running]
        while waiting and len(running) < n and not stop["now"]:
            g = waiting.pop(0)
            running[g] = start(g, game_state(g)["round"], s)
        if fixers is not None and not stop["now"]:
            try:
                fixers.tick()
            except Exception as e:     # a fault in the fixers' bookkeeping must not stop the reviewers
                print("%s fixers: %s: %s" % (_now(), type(e).__name__, e), flush=True)
        if time.time() - last > 600:
            print("%s %s%s" % (_now(), " | ".join("%s r%d pass %d" % (g, r["rnd"], r["pass"]) for g, r in running.items())
                               or "no reviewer", " || " + (fixers.status() or "no fixer") if fixers is not None else ""), flush=True)
            last = time.time()
        for _ in range(int(s["watch_poll_s"])):
            if stop["now"]:
                break
            time.sleep(1)
    for g, r in running.items():
        r["p"].terminate()
    if fixers is not None:
        fixers.stop()
    for g, r in running.items():
        try:
            r["p"].wait(timeout=60)
        except subprocess.TimeoutExpired:
            r["p"].kill()
        r["out"].close()
        r["err"].close()
    print("qc watch: stopped; %d reviews left to resume" % len(running), flush=True)
    sys.exit(143)


# --- earlier rounds into out/qc ----------------------------------------------------------------
def import_history(queue_latest=True, log=print):
    """The rounds built before the loop moved to CoreWeave (out/qc_out/<game>/round-NN, their feedback
    from the Windows reviewers in out/qc_in/<game>/round-NN/feedback, the master session's triage in
    out/qc_out/triage_<game>_roundNN.json) into out/qc, as hard links. Rebuilds each game's ledger by
    replaying its rounds, sets its id counter past the highest id, and (queue_latest) queues each
    game's newest round if it has no findings yet. Safe to run again."""
    import glob as _glob
    src_root = os.path.join(paths.OUT, "qc_out")
    in_root = os.path.join(paths.OUT, "qc_in")
    games = sorted(d for d in os.listdir(src_root) if os.path.isdir(os.path.join(src_root, d)) and
                   _glob.glob(os.path.join(src_root, d, "round-*", "manifest.json")))
    for game in games:
        rounds = sorted(int(os.path.basename(r)[6:]) for r in _glob.glob(os.path.join(src_root, game, "round-*"))
                        if os.path.exists(os.path.join(r, "manifest.json")))
        for rnd in rounds:
            dest = round_dir(game, rnd)
            if not os.path.exists(os.path.join(dest, "manifest.json")):
                _link_tree(os.path.join(src_root, game, round_name(rnd)), dest)
            fb_src = os.path.join(in_root, game, round_name(rnd), "feedback")
            if os.path.isdir(fb_src) and not os.path.exists(os.path.join(feedback_dir(game, rnd), "findings.json")):
                shutil.copytree(fb_src, feedback_dir(game, rnd), dirs_exist_ok=True)
        # the ledger, replayed round by round
        led = {"game": game, "findings": {}}
        top = 0
        for rnd in rounds:
            f = os.path.join(feedback_dir(game, rnd), "findings.json")
            if not os.path.exists(f):
                continue
            data = read_json(f)
            asked = [i for i, e in led["findings"].items() if _status(e) in LIVE and int(e.get("first_round") or 0) < rnd]
            said = set()
            for x in data.get("findings", []):
                fid = x.get("id")
                if not fid:
                    continue
                top = max(top, int(fid.rsplit("-", 1)[1]))
                e = _entry(led, fid, game)
                e.setdefault("source", "agent")
                e.setdefault("first_round", rnd)
                e["last_round"] = rnd
                e.update({k: x[k] for k in FIELDS if x.get(k) is not None})
                if x.get("same_as"):
                    e["same_as"] = x["same_as"]
                kind = "new" if x.get("status", "new") == "new" else "still_present"
                e["history"].append({"round": rnd, "source": "agent", "kind": kind, "at": "imported"})
                said.add(fid)
                if x.get("previous_id"):
                    said.add(x["previous_id"])
            for gn in data.get("gone", []):
                fid = gn.get("previous_id")
                if fid in led["findings"]:
                    led["findings"][fid]["history"].append({"round": rnd, "source": "agent", "kind": "gone",
                                                            "note": gn.get("why", ""), "at": "imported"})
                    said.add(fid)
            for fid in asked:
                if fid not in said:
                    led["findings"][fid]["history"].append({
                        "round": rnd, "source": "agent", "kind": "unknown", "at": "imported",
                        "note": "not acknowledged by the %s reviewer (found when importing)" % round_name(rnd)})
            tf = os.path.join(src_root, "triage_%s_round%02d.json" % (game, rnd))
            if os.path.exists(tf):
                for t in read_json(tf).get("findings", []):
                    e = led["findings"].get(t.get("id"))
                    if not e:
                        continue
                    status = {"not a fault": "not_a_fault"}.get(t.get("status"), t.get("status"))
                    tri = {"status": status if status in TRIAGE else "open",
                           "note": t.get("fix") or t.get("reason") or "", "round": rnd, "at": "imported"}
                    e["triage"] = tri
                    e["history"].append(dict(tri, source="triage", kind="triage_" + tri["status"]))
        for e in led["findings"].values():
            e["status"] = _status(e)
        with _locked():
            write_json(ledger_path(game), led)
            st = load_state()
            g = st.setdefault("games", {}).setdefault(game, {})
            g["next_id"] = max(int(g.get("next_id") or 1), top + 1)
            last = rounds[-1]
            reviewed = os.path.exists(os.path.join(feedback_dir(game, last), "findings.json"))
            if g.get("state") not in ("queued", "reviewing"):
                g.update(round=last, state="reviewed" if reviewed else "imported", note="imported %s" % _now())
            write_json(STATE, st)
        if queue_latest and not os.path.exists(os.path.join(feedback_dir(game, rounds[-1]), "findings.json")) \
                and game_state(game).get("state") not in ("queued", "reviewing"):
            enqueue(game, rounds[-1])
        log("%s: rounds %s, %d findings in the ledger (%s), next id %s-%03d, state %s" % (
            game, ",".join(map(str, rounds)), len(led["findings"]),
            ", ".join("%s %d" % (k, sum(1 for e in led["findings"].values() if e["status"] == k)) for k in LIVE + CLOSED),
            game, game_state(game).get("next_id"), game_state(game).get("state")))
