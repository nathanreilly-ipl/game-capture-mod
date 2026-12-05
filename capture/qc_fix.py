"""The QC fixers (docs/QC_LOOP.md, "Fixers"): Claude sessions that fix a game's reviewed QC round, each
on one GPU of the QC host, in a clone of its own, running its game in a sandbox (qc_sandbox.wrap_fixer).
Game-agnostic: nothing here knows a game.

    capture qc host                              reviewers and fixers, for good (process-host run qc-host)
    capture qc fix status                        games, jobs and what waits on the master session
    capture qc fix approve <job> [--note]        merge a fix that waits for the master session
    capture qc fix approve <job> --merged <sha>  the master session merged it by hand
    capture qc fix deny <job> --note "..."       back to a fixer, the same branch and session
    capture qc fix hold|release <game>           keep a game away from the fixers (or give it back)
    capture qc fix round <game>                  queue the round job again (after a failed one)
    capture qc fix check --game G [--start]      prove the fixers' sandbox on this node (in a GPU step)
    capture qc fix run <job>                     one job (what a fixer slot's Slurm step runs)

A game goes round this loop, one job at a time (Nathan, 2026-12-03):

    reviewed round N (open findings)
      -> fix job: a fixer triages and fixes on branch fix/<game>-round-NN, checks the fix with targeted
         measurements (a probe, hold_step_check, a short clip), commits, writes its hand-off
      -> merge gate: every changed file under adapters/<game>/, a clean rebase onto master and the
         no-game tests and the Lua check passing: merged and pushed at once; anything else waits for the
         master session (approve, or deny: the same branch back to a fixer, its session resumed)
      -> round job: the round's takes again from merged master, tools/qc_round.py builds round N+1
      -> the reviewers review round N+1; once reviewed, the game can have its next fix job.

The free slot takes, in order: a round job, a denied fix, then the game whose latest review finished
longest ago and still has open findings. A game is held from its fix job until its next round is
reviewed, so no two jobs work on one game, and each fix job starts from a master that has the game's
earlier fixes.

Each slot keeps a clone (~/projects/<repo>-fix-<slot>, `git clone --shared`: the main repository's
objects borrowed read-only, so a fixer cannot move master); each game has one fixer instance
(capture/host/instances.py, instance 50; the capture pool uses 1..8) and each slot a display
(:160 + slot). Out/qc/fix/ holds state.json, jobs/<id>/ (job.json, prompt.md, the agent's output,
handoff/, the fixer's own out/, result.json) and cache/<game>/ (shader caches kept between jobs).
"""
import contextlib
import datetime
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import uuid

from . import config, paths, qc, qc_sandbox
from .util import read_json, write_json

REPO = qc.REPO
FIX = os.path.join(qc.ROOT, "fix")
STATE = os.path.join(FIX, "state.json")
PROMPT = os.path.join(REPO, "docs", "qc", "fixer.md")
TESTS = ["tests/test_install.py", "tests/test_obstacle_policy.py", "tests/test_providers.py", "tests/test_qc.py",
         "tests/test_qc_site.py", "tests/test_qc_tools.py", "tests/test_instances.py", "tests/test_qc_fix.py"]
DEFAULTS = {"fixers": 4, "model": "opus", "effort": "medium", "budget_h": 8.0, "wrapup_min": 30, "max_passes": 3,
            "games": None, "hold": [], "jobid": None, "cpus": 8, "mem": "48G", "display_base": 160, "instance": 50,
            "srun_extra": [], "agent_cmd": None, "gate_tests": True, "round_timeout_h": 12.0}
STAGES = ("fixing", "submitted", "denied", "merged", "rounding", "round_failed", "in_review", "nothing", "failed")


def settings(**over):
    s = dict(DEFAULTS, **config.section("qc_fix"))
    s.update({k: v for k, v in over.items() if v is not None})
    return s


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# --- state ------------------------------------------------------------------------------------
@contextlib.contextmanager
def _locked():
    os.makedirs(FIX, exist_ok=True)
    lock = STATE + ".lock"
    t0 = time.time()
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.time() - t0 > 30:
                os.remove(lock)
                continue
            time.sleep(0.1)
    try:
        yield
    finally:
        os.close(fd)
        os.remove(lock)


def load_state():
    return read_json(STATE) if os.path.exists(STATE) else {"games": {}, "jobs": {}}


def _change(fn):
    """fn(state) changes the state in place, under the lock; returns what fn returns."""
    with _locked():
        st = load_state()
        st.setdefault("games", {})
        st.setdefault("jobs", {})
        r = fn(st)
        write_json(STATE, st)
        return r


def set_game(game, **values):
    return _change(lambda st: st["games"].setdefault(game, {}).update(values, since=_now()))


def set_job(job_id, **values):
    def f(st):
        st["jobs"].setdefault(job_id, {}).update(values)
        p = job_path(job_id)
        if os.path.isdir(os.path.dirname(p)):
            write_json(p, st["jobs"][job_id])
        return st["jobs"][job_id]
    return _change(f)


def job_dir(job_id):
    return os.path.join(FIX, "jobs", job_id)


def job_path(job_id):
    return os.path.join(job_dir(job_id), "job.json")


def clone_dir(slot):
    return os.path.join(os.path.dirname(REPO), "%s-fix-%d" % (os.path.basename(REPO), int(slot)))


def gate_dir():
    return os.path.join(os.path.dirname(REPO), "%s-gate" % os.path.basename(REPO))


def branch_name(game, rnd):
    return "fix/%s-%s" % (game, qc.round_name(rnd))


def event(kind, game, rnd, **data):
    return qc.write_event(kind, game, rnd, **dict(data, review="fix"))


# --- the queue --------------------------------------------------------------------------------
def open_findings(game):
    return [fid for fid, e in qc.load_ledger(game)["findings"].items() if qc._status(e) in qc.LIVE]


def enabled(game, s):
    return (not s.get("games") or game in s["games"]) and game not in (s.get("hold") or [])


def candidates(s, busy=()):
    """Jobs to start, best first: [(kind, game, job_id or None)]."""
    st = load_state()
    qs = qc.load_state().get("games", {})
    out = []
    for g, v in st["games"].items():
        if g in busy or not enabled(g, s):
            continue
        if v.get("stage") == "merged":
            out.append((0, v.get("since", ""), ("round", g, v.get("job"))))
        elif v.get("stage") == "denied":
            out.append((1, v.get("since", ""), ("fix", g, v.get("job"))))
    for g, q in qs.items():
        if g in busy or not enabled(g, s):
            continue
        v = st["games"].get(g, {})
        if v.get("stage") not in (None, "in_review", "idle"):
            continue
        if q.get("state") != "reviewed" or not q.get("round"):
            continue
        rnd = int(q["round"])
        if rnd <= int(v.get("fixed_round") or 0) or not open_findings(g):
            continue
        out.append((2, q.get("finished_at") or "", ("fix", g, None)))
    return [c for _, _, c in sorted(out)]


def new_fix_job(game, s):
    rnd = int(qc.game_state(game)["round"])
    job_id = "%s-%s-%s" % (game, qc.round_name(rnd), datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(job_dir(job_id), exist_ok=True)
    set_job(job_id, id=job_id, kind="fix", game=game, round=rnd, branch=branch_name(game, rnd), created=_now(),
            attempts=0, passes=0, session_id=None, state="queued", notes=[])
    set_game(game, stage="fixing", round=rnd, job=job_id)
    return job_id


# --- clones -----------------------------------------------------------------------------------
def _git(cwd, *args, check=True, timeout=600):
    r = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError("git %s (in %s): %s" % (" ".join(args), cwd, (r.stderr or r.stdout).strip()[-600:]))
    return r.stdout.strip()


def ensure_clone(path, log=log):
    """A clone of the main repository borrowing its objects (git clone --shared), with out/ linked to the
    real out folder and its own .venv."""
    if not os.path.isdir(os.path.join(path, ".git")):
        log("making %s" % path)
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", REPO, path], check=True)
        for k in ("user.name", "user.email"):
            v = _git(REPO, "config", k, check=False)
            if v:
                _git(path, "config", k, v)
    link = os.path.join(path, "out")
    if not os.path.islink(link):
        os.symlink(qc_sandbox.real_out(), link)
    return path


def salvage(job, log=log):
    """An interrupted fix job's work, kept: in the clone of the slot it ran on, if that still has the job's
    branch checked out, everything changed is committed on the branch and the branch pushed to the main
    repository, so that the resumed job (on any slot) starts from it. Before this (2026-12-05), the next job
    on that slot reset the clone and the work was lost."""
    path = clone_dir(job["slot"]) if job.get("slot") is not None else None
    if not path or not os.path.isdir(os.path.join(path, ".git")):
        return None
    if _git(path, "rev-parse", "--abbrev-ref", "HEAD", check=False) != job["branch"]:
        return None
    try:
        if _git(path, "status", "--porcelain", check=False):
            _git(path, "add", "-A")
            _git(path, "commit", "-q", "-m", "wip: %s, interrupted (the QC host moved); resumed from here" % job["id"])
        _git(path, "push", "-q", "-f", "origin", "%s:refs/heads/%s" % (job["branch"], job["branch"]))
        head = _git(path, "rev-parse", "HEAD")
        log("fix job %s: its work kept on %s (%s)" % (job["id"], job["branch"], head[:9]))
        return head
    except (RuntimeError, subprocess.SubprocessError) as ex:
        log("fix job %s: its work could not be kept: %s" % (job["id"], ex))
        return None


def checkout(path, branch, start, log=log):
    """branch checked out in the clone: made at `start` (a commit or ref of the main repository), or
    taken as the main repository has it when start is None (a denied fix). Untracked files go, but
    out and .venv stay."""
    _git(path, "fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*")
    _git(path, "reset", "-q", "--hard")
    _git(path, "clean", "-qfdx", "-e", ".venv", "-e", "out")
    _git(path, "checkout", "-q", "-B", branch, start or ("origin/" + branch))
    lock = os.path.join(path, "uv.lock")
    stamp = os.path.join(path, ".venv", ".synced_lock")
    have = open(stamp).read() if os.path.exists(stamp) else ""
    want = open(lock).read() if os.path.exists(lock) else ""
    if have != want:
        log("uv sync in %s" % path)
        subprocess.run([_uv(), "sync", "--frozen", "--project", path], check=True, capture_output=True)
        with open(stamp, "w") as f:
            f.write(want)
    return _git(path, "rev-parse", "HEAD")


def _uv():
    import shutil
    return shutil.which("uv") or os.path.join(os.path.expanduser("~"), ".local", "bin", "uv")


# --- instances --------------------------------------------------------------------------------
def prepare_instance(game, k, log=log):
    """The fixers' instance of the game, made or brought up to date from the installed game (as the
    capture pool does), with paths under out/'s real path (the sandbox shows out/ there)."""
    from . import adapters_registry
    from .host import instances, proton
    adapters_registry.get(game)
    base = config.installed_game(game)
    gdir = base.get("game_dir")
    if not gdir:
        raise RuntimeError("%s has no installed game folder in out/config.json" % game)
    bprefix = base.get("prefix") or os.path.join(paths.OUT, "proton", proton._PREFIX_OF.get(game, game))
    return instances.prepare(game, k, gdir, bprefix, log=log)


def install_scripts(clone, game, s, log=log):
    """The clone's own scripts into the fixers' instance of the game (`install --only scripts`): a job
    never runs on what an earlier job left there. Its install record is the instance's own."""
    from .host import instances
    env = dict(os.environ, CAPTURE_OUT=qc_sandbox.real_out(), CAPTURE_INSTANCE=str(s["instance"]), PYTHONPATH=clone)
    r = subprocess.run([_uv(), "run", "--quiet", "--project", clone, "python", "-m", "capture", "install", game,
                        "--game-dir", instances.game_dir(game, int(s["instance"])), "--only", "scripts"],
                       cwd=clone, env=env, capture_output=True, text=True, timeout=900)
    log("scripts into instance %s/%s: exit %d %s" % (game, s["instance"], r.returncode,
                                                    (r.stdout + r.stderr).strip().splitlines()[-1:] if r.stdout or r.stderr else ""))
    if r.returncode != 0:
        raise RuntimeError("install --only scripts into the instance failed: %s" % (r.stdout + r.stderr)[-1500:])


def hard_links(game_dir):
    """{relative path: [size, mtime_ns]} of the files hard-linked into an instance's game folder (the
    installed game's own: a write to one reaches the installed game)."""
    out = {}
    for d, _, files in os.walk(game_dir):
        for n in files:
            p = os.path.join(d, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if st.st_nlink > 1:
                out[os.path.relpath(p, game_dir)] = [st.st_size, st.st_mtime_ns]
    return out


# --- the fixer --------------------------------------------------------------------------------
def _values(job, s, slot):
    game, rnd = job["game"], int(job["round"])
    jd = job_dir(job["id"])
    return {"game": game, "round": str(rnd), "round_name": qc.round_name(rnd), "job": job["id"],
            "round_dir": qc.round_dir(game, rnd), "feedback_dir": qc.feedback_dir(game, rnd),
            "report": os.path.join(qc.feedback_dir(game, rnd), "report.md"),
            "findings": os.path.join(qc.feedback_dir(game, rnd), "findings.json"),
            "ledger": qc.ledger_path(game), "notes": os.path.join(qc.ROOT, game, "notes.json"),
            "open": ", ".join(open_findings(game)) or "(none)",
            "clone": clone_dir(slot), "branch": job["branch"], "instance": str(s["instance"]),
            "display": ":%d" % (int(s["display_base"]) + int(slot)), "handoff": os.path.join(jd, "handoff", "handoff.json"),
            "handoff_dir": os.path.join(jd, "handoff"), "budget_h": "%g" % float(s["budget_h"]),
            "out": qc_sandbox.real_out(), "model": s.get("model") or ""}


def prompt(job, s, slot):
    text = open(PROMPT, encoding="utf-8").read()
    for k, v in _values(job, s, slot).items():
        text = text.replace("{{%s}}" % k, v)
    return text


RESUME = """Your fix of {game} {round_name} is not finished.{why}

Carry on from where you stopped, in the same clone and branch ({branch}). When you are done, commit and
write the hand-off ({handoff}) as the first prompt asks; the master session reads only that file."""

WRAPUP = """Your time for this fix job is up. In the next minutes, and without starting anything long: commit what
you have that works (revert what does not), and write the hand-off ({handoff}) with a triage line for
every open finding (open, with what you found so far, for those you did not get to)."""


def agent_command(s, session_id=None, resume=None):
    if s.get("agent_cmd"):
        return shlex.split(s["agent_cmd"])
    cmd = [qc._claude(qc.settings()), "-p", "--model", s["model"], "--output-format", "json", "--strict-mcp-config",
           "--dangerously-skip-permissions", "--disallowedTools", "WebFetch", "WebSearch"]
    if s.get("effort"):
        cmd += ["--effort", str(s["effort"])]
    if resume:
        cmd += ["--resume", resume]
    elif session_id:
        cmd += ["--session-id", session_id]
    return cmd


def camrigs_repo():
    """The camera-rig repository's checkout: the main repository's submodule (a slot's clone, made with
    `git clone --shared`, has the submodule's folder empty)."""
    return os.path.join(REPO, "third_party", "gamecapture-camera-rigs-huixin")


def _sandbox_paths(job, s):
    """(rw, ro) real paths the fixer of this job sees besides its own."""
    from .host import instances
    game, rnd = job["game"], int(job["round"])
    rw = [os.path.realpath(instances.root(game, int(s["instance"])))]
    ro = [qc.round_dir(game, rnd), qc.ledger_path(game)]
    notes = os.path.join(qc.ROOT, game, "notes.json")
    if os.path.exists(notes):
        ro.append(notes)
    for t in source_takes(game, rnd):
        ro.append(t)
    if os.path.isdir(camrigs_repo()):
        ro.append(camrigs_repo())
    return rw, [p for p in ro if os.path.exists(p)]


def source_takes(game, rnd):
    """The take folders (under out/takes) a round was built from."""
    man = os.path.join(qc.round_dir(game, rnd), "manifest.json")
    if not os.path.exists(man):
        return []
    out = []
    for t in read_json(man).get("takes", []):
        src = t.get("source")
        if src:
            p = os.path.realpath(os.path.join(qc_sandbox.real_out(), src))
            if os.path.isdir(p):
                out.append(p)
    return out


def run_fixer(job, s, slot, text, resume=None, timeout_s=None):
    """One pass of the fixer in its sandbox; returns (exit code, session id)."""
    jd = job_dir(job["id"])
    session_id = None if resume or s.get("agent_cmd") else str(uuid.uuid4())
    cmd = agent_command(s, session_id=session_id, resume=resume)
    env = dict(os.environ, QC_GAME=job["game"], QC_ROUND=str(job["round"]), QC_JOB=job["id"],
               CAPTURE_INSTANCE=str(s["instance"]), CAPTURE_DISPLAY=":%d" % (int(s["display_base"]) + int(slot)),
               CAMRIGS_REPO=camrigs_repo())
    rw, ro = _sandbox_paths(job, s)
    argv, inner = qc_sandbox.wrap_fixer(cmd, env, clone=clone_dir(slot), job_dir=jd, rw=rw, ro=ro,
                                        cache=os.path.join(FIX, "cache", job["game"]))
    n = int(job.get("passes") or 0) + 1
    out_path = os.path.join(jd, "agent_output.json" if n == 1 else "agent_output_pass%d.json" % n)
    with open(os.path.join(jd, "prompt.md" if n == 1 else "prompt_pass%d.md" % n), "w", encoding="utf-8") as f:
        f.write(text)
    set_job(job["id"], passes=n, session_id=resume or session_id or job.get("session_id"), state="running")
    with open(out_path, "wb") as out, open(os.path.join(jd, "agent_stderr.log"), "ab") as err:
        p = subprocess.Popen(argv, env=inner, stdin=subprocess.PIPE, stdout=out, stderr=err, start_new_session=True)
        p.stdin.write(text.encode("utf-8"))
        p.stdin.close()
        stop = {"sig": None}

        def on_term(signum, frame):
            stop["sig"] = signum
        old = signal.signal(signal.SIGTERM, on_term)
        t0 = time.time()
        try:
            while p.poll() is None:
                if stop["sig"] or (timeout_s and time.time() - t0 > timeout_s):
                    os.killpg(p.pid, signal.SIGTERM)
                    try:
                        p.wait(timeout=60)
                    except subprocess.TimeoutExpired:
                        os.killpg(p.pid, signal.SIGKILL)
                        p.wait()
                    break
                time.sleep(2)
        finally:
            signal.signal(signal.SIGTERM, old)
    if stop["sig"]:
        raise KeyboardInterrupt("stopped by signal %s" % stop["sig"])
    sid = resume or session_id
    try:
        sid = read_json(out_path).get("session_id") or sid
    except (OSError, ValueError):
        pass
    if login_failed(out_path):
        set_job(job["id"], login_failed=_now())
    return p.returncode, sid, (timeout_s and time.time() - t0 > timeout_s)


def login_failed(out_path):
    """The agent's pass ended on the Claude login (its time limit reached, 2026-12-04: both fixers' passes
    failed one after another and the loop stood still for 8 hours behind a 'no hand-off')."""
    try:
        r = read_json(out_path)
    except (OSError, ValueError):
        return False
    text = str(r.get("result") or "")
    return bool(r.get("is_error")) and any(k in text for k in ("Failed to authenticate", "claude auth login", "setup-token"))


def read_handoff(job):
    """(hand-off dict or None, [problems])."""
    p = os.path.join(job_dir(job["id"]), "handoff", "handoff.json")
    if not os.path.exists(p):
        return None, ["no hand-off (%s)" % p]
    try:
        h = read_json(p)
    except (OSError, ValueError) as e:
        return None, ["the hand-off does not parse: %s" % e]
    probs = []
    led = qc.load_ledger(job["game"])["findings"]
    seen = set()
    for t in h.get("triage") or []:
        if t.get("id") not in led:
            probs.append("triage names %s, which is not in the ledger" % t.get("id"))
        elif t.get("status") not in qc.TRIAGE:
            probs.append("triage of %s: status %r is not one of %s" % (t.get("id"), t.get("status"), ", ".join(qc.TRIAGE)))
        seen.add(t.get("id"))
    missing = [f for f in open_findings(job["game"]) if f not in seen]
    if missing:
        probs.append("no triage line for open findings %s" % ", ".join(missing))
    return h, probs


def _enter_domain():
    """This job's Landlock domain (capture/landlock.py), entered once: every pass's sandbox and the game
    a pass leaves running share it, and nothing in it reaches a process outside (the QC host, another
    slot, the capture pool). What is left running when the job ends dies with its Slurm step."""
    from . import landlock
    if not landlock.active():
        landlock.restrict_self()


def run_fix(job_id, slot, s=None):
    """A fix job, inside its Slurm step: the instance, the clone, the fixer's passes, the checks after."""
    s = s or settings()
    job = load_state()["jobs"][job_id]
    jd = job_dir(job_id)
    game = job["game"]
    log("fix job %s on slot %s (%s)" % (job_id, slot, os.environ.get("SLURM_STEP_ID", "no step")))
    _enter_domain()
    rec = prepare_instance(game, int(s["instance"]))
    links_before = hard_links(rec["game_dir"])
    clone = ensure_clone(clone_dir(slot))
    again = bool(job.get("attempts"))            # denied or interrupted: its own branch, its session resumed
    resume = job.get("session_id") if again else None
    if again and _git(REPO, "rev-parse", "-q", "--verify", "refs/heads/" + job["branch"], check=False):
        head = checkout(clone, job["branch"], None)
    elif again:                                  # interrupted before anything reached the main repository
        log("%s is not in the main repository: the resumed job starts again from its base" % job["branch"])
        head = checkout(clone, job["branch"], job.get("base") or "origin/master")
    else:
        head = checkout(clone, job["branch"], "origin/master")
        set_job(job_id, base=head)
    install_scripts(clone, game, s)
    set_job(job_id, attempts=int(job.get("attempts") or 0) + 1, slot=slot, started=_now(), host=os.uname().nodename,
            login_failed=None)
    job = load_state()["jobs"][job_id]
    v = _values(job, s, slot)
    if again:
        notes = job.get("notes") or []
        why = (" The master session sent it back: %s" % notes[-1]["note"]) if notes else \
              " It was interrupted (the machine it ran on restarted)."
        text = RESUME.format(why=why, **v)
    else:
        text = prompt(job, s, slot)
    budget = float(s["budget_h"]) * 3600
    t0 = time.time()
    code, sid, late = run_fixer(job, s, slot, text, resume=resume, timeout_s=budget)
    passes = 1
    while True:
        job = load_state()["jobs"][job_id]
        h, probs = read_handoff(job)
        if job.get("login_failed"):         # no pass can run until someone logs in again
            break
        if late:
            code, sid, _ = run_fixer(job, s, slot, WRAPUP.format(**v), resume=sid, timeout_s=float(s["wrapup_min"]) * 60)
            job = load_state()["jobs"][job_id]
            h, probs = read_handoff(job)
            break
        if not probs or passes >= int(s["max_passes"]) or not sid or s.get("agent_cmd"):
            break
        passes += 1
        left = max(600.0, budget - (time.time() - t0))
        code, sid, late = run_fixer(job, s, slot, RESUME.format(why=" The hand-off is not complete: " + "; ".join(probs), **v),
                                    resume=sid, timeout_s=left)
    commits = _git(clone, "rev-list", "--count", "%s..HEAD" % job.get("base", "origin/master"), check=False)
    dirty = _git(clone, "status", "--porcelain", "--untracked-files=no", check=False)
    links_after = hard_links(rec["game_dir"])
    changed = sorted(k for k, v2 in links_before.items() if links_after.get(k) not in (None, v2))
    result = {"exit": code, "session_id": sid, "handoff": h is not None, "problems": probs, "commits": int(commits or 0),
              "head": _git(clone, "rev-parse", "HEAD"), "uncommitted": dirty.splitlines()[:50],
              "linked_files_changed": changed, "finished": _now(), "late": bool(late),
              "login_failed": bool(load_state()["jobs"][job_id].get("login_failed"))}
    write_json(os.path.join(jd, "result.json"), result)
    qc_sandbox.cleanup(jd)
    set_job(job_id, state="finished", session_id=sid, result=result)
    log("fix job %s finished: %d commits, hand-off %s, problems %s, linked files changed %d" % (
        job_id, result["commits"], "yes" if h else "no", probs or "none", len(changed)))
    return 0 if h is not None else 1


# --- the merge gate ---------------------------------------------------------------------------
def changed_files(branch, base="master"):
    out = _git(REPO, "diff", "--name-only", "%s...%s" % (base, branch), check=False)
    return [l for l in out.splitlines() if l.strip()]


def fetch_branch(job):
    """The job's branch from its slot's clone into the main repository."""
    src = clone_dir(job["slot"])
    _git(REPO, "fetch", "-q", src, "+refs/heads/%s:refs/heads/%s" % (job["branch"], job["branch"]))
    return _git(REPO, "rev-parse", job["branch"])


def confined(files, game):
    return bool(files) and all(f.startswith("adapters/%s/" % game) for f in files)


def gate_check(job, s, log=log):
    """The branch rebased onto master in the gate clone, then the no-game tests and the Lua check.
    Returns (ok, rebased sha, report text)."""
    g = ensure_clone(gate_dir(), log=log)
    _git(g, "fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*")
    _git(g, "reset", "-q", "--hard")
    _git(g, "clean", "-qfdx", "-e", ".venv", "-e", "out")
    _git(g, "checkout", "-q", "-B", job["branch"], "origin/" + job["branch"])
    r = subprocess.run(["git", "-C", g, "rebase", "-q", "origin/master"], capture_output=True, text=True)
    if r.returncode != 0:
        subprocess.run(["git", "-C", g, "rebase", "--abort"], capture_output=True)
        return False, None, "the rebase onto master conflicts: %s" % (r.stdout + r.stderr).strip()[-800:]
    checkout(g, job["branch"], "HEAD")    # its .venv, as the lock now asks
    report = []
    if s.get("gate_tests", True):
        for t in TESTS + ["tools/check_lua.py"]:
            if not os.path.exists(os.path.join(g, t)):
                continue
            r = subprocess.run([_uv(), "run", "--quiet", "--project", g, "python", t], cwd=g, capture_output=True, text=True,
                               timeout=1800, env=dict(os.environ, PYTHONPATH=g))
            report.append("%s: exit %d%s" % (t, r.returncode, "" if r.returncode == 0 else "\n" + (r.stdout + r.stderr)[-1500:]))
            if r.returncode != 0:
                return False, None, "\n".join(report)
    return True, _git(g, "rev-parse", "HEAD"), "\n".join(report)


def merge(job, sha, log=log):
    """Fast-forwards master in the main repository to sha (the rebased branch) and pushes. The main
    working copy must be on master; git itself refuses when a local change would be overwritten."""
    if _git(REPO, "rev-parse", "--abbrev-ref", "HEAD") != "master":
        raise RuntimeError("the main repository is not on master")
    _git(REPO, "fetch", "-q", gate_dir(), "+refs/heads/%s:refs/heads/%s" % (job["branch"], job["branch"]))
    _git(REPO, "merge", "-q", "--ff-only", sha)
    push = subprocess.run(["git", "-C", REPO, "push", "-q", "origin", "master"], capture_output=True, text=True)
    log("merged %s into master (%s)%s" % (job["branch"], sha[:9], "" if push.returncode == 0 else
                                          "; push failed: " + push.stderr.strip()[-200:]))
    return push.returncode == 0


def apply_handoff(job, h, sha):
    """The hand-off's triage into the game's ledger and its notes into notes.json."""
    game, rnd = job["game"], int(job["round"])
    for t in h.get("triage") or []:
        note = (t.get("note") or "") + ((" (" + t["numbers"] + ")") if t.get("numbers") else "")
        try:
            qc.triage(game, t["id"], t["status"], note=note.strip(), rnd=rnd, commit=sha[:9] if sha else None)
        except (SystemExit, KeyError, ValueError) as e:
            log("triage of %s not applied: %s" % (t.get("id"), e))
    if h.get("notes"):
        p = os.path.join(qc.ROOT, game, "notes.json")
        notes = read_json(p) if os.path.exists(p) else {}
        for loc, lines in h["notes"].items():
            notes[loc] = list(lines) if lines else []
            if not notes[loc]:
                notes.pop(loc)
        write_json(p, notes)


def after_fix(job_id, s, log=log):
    """What happens once a fix job's step has ended: the merge gate, or an event for the master session."""
    job = load_state()["jobs"][job_id]
    game, rnd = job["game"], int(job["round"])
    res = job.get("result") or {}
    if res.get("login_failed"):
        set_game(game, stage="failed", job=job_id)
        event("fix_failed", game, rnd, job=job_id, exit=res.get("exit"), login_failed=True,
              note="the Claude login reached its limit mid-job (the fixer's passes failed to authenticate); nothing of "
                   "the job was applied. Log in again (/login or `claude auth login`), keep what the clone has "
                   "uncommitted (commit it on the job's branch and fetch the branch into the main repository: a resumed "
                   "job starts from the branch as the main repository has it), then `capture qc fix deny %s --note ...` "
                   "resumes its session" % job_id)
        return "failed"
    h, probs = read_handoff(job)
    if h is None:
        set_game(game, stage="failed", job=job_id)
        event("fix_failed", game, rnd, job=job_id, note="; ".join(probs) or "the fixer wrote no hand-off",
              exit=res.get("exit"))
        return "failed"
    if res.get("linked_files_changed"):
        event("fix_touched_installed_game", game, rnd, job=job_id, files=res["linked_files_changed"][:50],
              note="files hard-linked into the fixer's instance changed: the installed game changed with them")
    try:
        fetch_branch(job)
    except RuntimeError as e:
        set_game(game, stage="failed", job=job_id)
        event("fix_failed", game, rnd, job=job_id, note="the branch could not be fetched: %s" % e)
        return "failed"
    files = changed_files(job["branch"])
    set_job(job_id, files=files)
    if not files:
        apply_handoff(job, h, None)
        set_game(game, stage="nothing", job=job_id, fixed_round=rnd)
        event("fix_nothing", game, rnd, job=job_id, summary=h.get("summary", ""), problems=probs,
              note="no commits: triage applied; no round job (the game waits for the master session)")
        return "nothing"
    if confined(files, game) and not res.get("uncommitted"):
        ok, sha, report = gate_check(job, s, log=log)
        set_job(job_id, gate={"ok": ok, "report": report[-4000:], "at": _now()})
        if ok:
            try:
                merge(job, sha, log=log)
            except RuntimeError as e:
                ok, report = False, "the merge into master failed: %s" % e
        if ok:
            return merged(job_id, sha, auto=True)
        set_game(game, stage="submitted", job=job_id)
        event("fix_ready", game, rnd, job=job_id, branch=job["branch"], files=files, auto=False,
              why="the merge gate did not pass: %s" % report[-1500:], summary=h.get("summary", ""), problems=probs)
        return "submitted"
    set_game(game, stage="submitted", job=job_id)
    event("fix_ready", game, rnd, job=job_id, branch=job["branch"], files=files, auto=False,
          why="changes outside adapters/%s/" % game if not confined(files, game) else "uncommitted changes left",
          summary=h.get("summary", ""), problems=probs)
    return "submitted"


# what `capture install <game>` deploys from the repository (the script layer's scripts, The Witcher 3's script
# mod, Death Stranding's plug-in sources, visual presets) or its plan (the install steps, the lockfile, the game
# settings they write): a merged change there reaches the shared install only by an install
INSTALLED_DIRS = ("/lua/", "/ws/", "/plugin/", "/visual/")
INSTALLED_FILES = ("install.py", "install_enhanced.py", "mods.lock.json", "settings.py", "settings_menu.py", "raytracing.py")


def installed_changes(files):
    # session jobs (lua/jobs/) are read from the repository each session (Cyberpunk's staged into its
    # exchange folder by the adapter): a merge reaches them without an install
    return [f for f in files if "/lua/jobs/" not in "/" + f
            and (any(d in "/" + f for d in INSTALLED_DIRS) or os.path.basename(f) in INSTALLED_FILES)]


def merged(job_id, sha, auto, note=""):
    job = load_state()["jobs"][job_id]
    game, rnd = job["game"], int(job["round"])
    h, _ = read_handoff(job)
    apply_handoff(job, h or {}, sha)
    set_job(job_id, merged=sha, merged_at=_now(), merged_by="gate" if auto else "master", merge_note=note)
    set_game(game, stage="merged", job=job_id, fixed_round=rnd, merged=sha)
    files = installed_changes(job.get("files") or changed_files(job["branch"]))
    if files:
        event("install_changed", game, rnd, job=job_id, files=files,
              note="merged scripts or install steps reach the shared install only by `capture install %s` "
                   "(ask the capture pool first)" % game)
    event("fix_merged", game, rnd, job=job_id, commit=sha[:9], auto=auto, summary=(h or {}).get("summary", ""))
    return "merged"


def approve(job_id, note="", merged_sha=None, s=None):
    s = s or settings()
    job = load_state()["jobs"].get(job_id)
    if not job:
        raise SystemExit("no fix job %s" % job_id)
    if merged_sha:
        return merged(job_id, _git(REPO, "rev-parse", merged_sha), auto=False, note=note)
    ok, sha, report = gate_check(job, s)
    if not ok:
        raise SystemExit("the gate did not pass:\n" + report)
    merge(job, sha)
    return merged(job_id, sha, auto=False, note=note)


def deny(job_id, note):
    job = load_state()["jobs"].get(job_id)
    if not job:
        raise SystemExit("no fix job %s" % job_id)
    notes = (job.get("notes") or []) + [{"at": _now(), "note": note}]
    set_job(job_id, notes=notes, state="queued")
    set_game(job["game"], stage="denied", job=job_id)
    return "denied"


# --- the round job ----------------------------------------------------------------------------
def extra_takes(job_id, plan):
    """round_plan "extra": take folders the fixer captured itself with the fix (new sweeps, a new place), sent in
    the next round beside the retakes. The fixer names them as it sees them: under out/'s real path (its sandbox
    binds the job's out/ there) or relative to out/; they are found in the job's out/ first, then in out/."""
    out, found = qc_sandbox.real_out(), []
    for p in plan.get("extra") or []:
        rel = os.path.relpath(p, out) if os.path.isabs(p) else p
        if rel.startswith(".."):
            log("round_plan extra %s: not under out/, left out" % p)
            continue
        for base in (os.path.join(job_dir(job_id), "out"), out):
            d = os.path.realpath(os.path.join(base, rel))
            if os.path.isfile(os.path.join(d, "take.json")) and os.path.isdir(os.path.join(d, "package")):
                found.append(d)
                break
        else:
            log("round_plan extra %s: no finished take there, left out" % p)
    return found


def run_round(job_id, slot, s=None):
    """Retakes of the fixed round's takes from merged master, then tools/qc_round.py for the next round
    (not queued: the host queues it). Runs in the slot's clone at the merge commit, unsandboxed (our own
    code from master, no agent)."""
    s = s or settings()
    job = load_state()["jobs"][job_id]
    game, rnd = job["game"], int(job["round"])
    nxt = rnd + 1
    h, _ = read_handoff(job)
    h = h or {}
    plan = h.get("round_plan") or {}
    prepare_instance(game, int(s["instance"]))
    clone = ensure_clone(clone_dir(slot))
    head = checkout(clone, "qc-round/%s-%s" % (game, qc.round_name(nxt)), job["merged"])
    install_scripts(clone, game, s)
    man = read_json(os.path.join(qc.round_dir(game, rnd), "manifest.json"))
    entries = man.get("takes", [])
    reuse_names = set(plan.get("reuse") or [])
    retake = plan.get("retake", "all")
    queue_root = os.path.join(job_dir(job_id), "round_queue")
    from .queue import Queue
    q = Queue(queue_root)
    reuse, submitted = [], []
    for e in entries:
        src = os.path.realpath(os.path.join(qc_sandbox.real_out(), e.get("source", "")))
        if e["take"] in reuse_names or (retake != "all" and e["take"] not in retake):
            if os.path.isdir(src):
                reuse.append(src)
            continue
        t = read_json(os.path.join(src, "take.json"))
        sets = dict(t["settings"], qc_round=nxt)
        over = (plan.get("settings") or {})
        sets.update(over.get("*") or {})
        sets.update(over.get(e["take"]) or {})
        # run again (`capture qc fix round`): a take already done in this job's queue was made from the same
        # merge commit (the job id is a digest of its settings, the round included), so it is kept
        jid, state, new = q.submit(game, t["location"], t["rig_source"], sets)
        if state == "done":
            res = read_json(os.path.join(queue_root, "done", jid + ".json")).get("result") or {}
            if not os.path.isdir(res.get("take_dir") or ""):
                state = None
        if state not in ("done", "pending"):    # failed, or claimed by a run that was stopped: again
            jid, state, new = q.submit(game, t["location"], t["rig_source"], sets, force=True)
        submitted.append(jid)
    set_job(job_id, round_job={"next_round": nxt, "commit": head, "submitted": submitted, "reuse": reuse, "started": _now()})
    env = dict(os.environ, CAPTURE_OUT=qc_sandbox.real_out(), CAPTURE_INSTANCE=str(s["instance"]),
               CAPTURE_DISPLAY=":%d" % (int(s["display_base"]) + int(slot)), PYTHONPATH=clone, PYTHONUNBUFFERED="1",
               CAMRIGS_REPO=camrigs_repo())     # the takes' rigs come from the camera-rig repository
    t0 = time.time()
    retried = set()
    while time.time() - t0 < float(s["round_timeout_h"]) * 3600:
        if not os.listdir(os.path.join(queue_root, "pending")):
            # a take that failed is taken once more before the round fails: a game that did not come up on
            # its first start (Cyberpunk round 7, 2026-12-04: no loader heartbeat) fails one take of hours' work
            again = [jid for jid in submitted if jid not in retried
                     and os.path.exists(os.path.join(queue_root, "failed", jid + ".json"))]
            if not again:
                break
            for jid in again:
                log("take %s failed; once more" % jid)
                q.retry(jid)
                retried.add(jid)
            continue
        r = subprocess.run([_uv(), "run", "--quiet", "--project", clone, "python", "-m", "capture", "--queue", queue_root,
                            "worker", "--game", game, "--once"], cwd=clone, env=env)
        log("worker exit %d" % r.returncode)
    failed = sorted(os.listdir(os.path.join(queue_root, "failed")))
    takes = []
    for jid in submitted:
        p = os.path.join(queue_root, "done", jid + ".json")
        if os.path.exists(p):
            takes.append(read_json(p)["result"]["take_dir"])
    if failed or len(takes) != len(submitted):
        set_job(job_id, round_job=dict(load_state()["jobs"][job_id]["round_job"], failed=failed, takes=takes, finished=_now()))
        log("round job %s: %d of %d takes failed" % (job_id, len(submitted) - len(takes), len(submitted)))
        return 2
    extra = extra_takes(job_id, plan)
    if extra:
        log("round job %s: %d takes of the fixer's own added (round_plan extra)" % (job_id, len(extra)))
    # qc_round builds the round from --takes only; --reuse marks which of them were sent before
    args = [_uv(), "run", "--quiet", "--project", clone, "python", "tools/qc_round.py", game, str(nxt),
            "--takes"] + takes + reuse + extra
    if reuse:
        args += ["--reuse"] + reuse
    args += ["--changes", h.get("changes_since_last_round") or h.get("summary") or "fixes of %s" % qc.round_name(rnd),
             "--tools-new", h.get("tools_new") or "", "--no-queue"]
    r = subprocess.run(args, cwd=clone, env=env)
    set_job(job_id, round_job=dict(load_state()["jobs"][job_id]["round_job"], takes=takes, built=r.returncode == 0,
                                    finished=_now()))
    return 0 if r.returncode == 0 else 3


def after_round(job_id, code):
    job = load_state()["jobs"][job_id]
    game, rnd = job["game"], int(job["round"])
    rj = job.get("round_job") or {}
    nxt = int(rj.get("next_round") or rnd + 1)
    if code == 0 and os.path.exists(os.path.join(qc.round_dir(game, nxt), "manifest.json")):
        tag = "qc/%s/%s" % (game, qc.round_name(nxt))
        subprocess.run(["git", "-C", REPO, "fetch", "-q", clone_dir(job["slot"]), "+refs/tags/%s:refs/tags/%s" % (tag, tag)],
                       capture_output=True)
        subprocess.run(["git", "-C", REPO, "push", "-q", "origin", tag], capture_output=True)
        qc.enqueue(game, nxt, force=True)
        set_game(game, stage="in_review", round=nxt, job=job_id)
        event("fix_round_queued", game, nxt, job=job_id, commit=(job.get("merged") or "")[:9])
        return "in_review"
    set_game(game, stage="round_failed", job=job_id)
    event("fix_round_failed", game, rnd, job=job_id, code=code, failed=rj.get("failed"),
          note="the round job did not build %s (see %s); `capture qc fix round %s` runs it again"
               % (qc.round_name(nxt), job_dir(job_id), game))
    return "round_failed"


# --- the slots ---------------------------------------------------------------------------------
def host_job():
    """The Slurm job this process runs in: SLURM_JOB_ID, else (process-host drops SLURM_* from its runs)
    the process-host job serving on this node (its host.json), else our job here named process-host."""
    if os.environ.get("SLURM_JOB_ID"):
        return os.environ["SLURM_JOB_ID"]
    import socket
    node = socket.gethostname()
    p = os.path.join(os.environ.get("PROCESS_HOST_DIR") or os.path.expanduser("~/.local/state/process-host"), "host.json")
    try:
        h = read_json(p)
        if h.get("node") == node and h.get("job"):
            return str(h["job"])
    except (OSError, ValueError):
        pass
    r = subprocess.run(["squeue", "-h", "-u", os.environ.get("USER", ""), "-w", node, "-n", "process-host", "-o", "%i"],
                       capture_output=True, text=True)
    ids = r.stdout.split()
    return ids[0] if len(ids) == 1 else None


def step_command(s, slot, kind, job_id):
    """The Slurm step a slot runs a job in: one GPU, real cores (Wine uses CPUs below 64 only)."""
    jobid = s.get("jobid") or host_job()
    inner = [_uv(), "run", "--quiet", "--project", REPO, "python", "-m", "capture", "qc", "fix", "run", job_id,
             "--slot", str(slot), "--kind", kind]
    if not jobid:
        return inner
    # one task, said outright: the QC host's runs have no SLURM_* (process-host drops them), and srun then
    # chose two tasks, two copies of the job on one slot (2026-12-04)
    return (["srun", "--jobid=%s" % jobid, "--exact", "-N", "1", "-n", "1", "--gres=gpu:1", "-c", str(s["cpus"]),
             "--hint=nomultithread",
             "--mem=%s" % s["mem"], "-J", "qcfix-%d" % int(slot), "--kill-on-bad-exit=1"] + list(s.get("srun_extra") or []) + inner)


class Fixers:
    """The fixer slots of the QC host: started from `capture qc host`'s loop, one tick per poll."""

    def __init__(self, s):
        self.s = s
        self.n = int(s["fixers"])
        self.running = {}          # slot -> {"p", "kind", "job", "game", "log"}
        self._recover()

    def _recover(self):
        """Jobs whose step died with the last host (process-host moved): fix jobs resume their session,
        round jobs run again."""
        st = load_state()
        for g, v in st["games"].items():
            if v.get("stage") == "fixing" and v.get("job") and (st["jobs"].get(v["job"]) or {}).get("state") == "running":
                salvage(st["jobs"][v["job"]])
                set_job(v["job"], state="queued")
                set_game(g, stage="denied", job=v["job"])     # back first in line, its session resumed
                log("fix job %s was interrupted: it resumes first" % v["job"])
            elif v.get("stage") == "rounding":
                set_game(g, stage="merged", job=v.get("job"))
                log("round job of %s was interrupted: it runs again" % g)

    def busy_games(self):
        return {r["game"] for r in self.running.values()}

    def tick(self):
        for slot, r in list(self.running.items()):
            if r["p"].poll() is None:
                continue
            r["log"].close()
            del self.running[slot]
            code = r["p"].returncode
            try:
                if r["kind"] == "fix":
                    log("slot %d: fix job %s ended (%s): %s" % (slot, r["job"], code, after_fix(r["job"], self.s)))
                else:
                    log("slot %d: round job %s ended (%s): %s" % (slot, r["job"], code, after_round(r["job"], code)))
            except Exception as e:
                log("slot %d: after %s %s: %s: %s" % (slot, r["kind"], r["job"], type(e).__name__, e))
                event("fix_host_error", r["game"], int(load_state()["jobs"][r["job"]]["round"]), job=r["job"],
                      note="%s: %s" % (type(e).__name__, e))
        free = [k for k in range(1, self.n + 1) if k not in self.running]
        if not free:
            return
        for kind, game, job_id in candidates(self.s, busy=self.busy_games()):
            if not free:
                break
            slot = free.pop(0)
            if kind == "fix" and not job_id:
                job_id = new_fix_job(game, self.s)
            else:
                set_game(game, stage="fixing" if kind == "fix" else "rounding", job=job_id)
            os.makedirs(job_dir(job_id), exist_ok=True)
            lp = open(os.path.join(job_dir(job_id), "%s_step.log" % kind), "ab")
            cmd = step_command(self.s, slot, kind, job_id)
            p = subprocess.Popen(cmd, cwd=REPO, stdout=lp, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 start_new_session=True)
            self.running[slot] = {"p": p, "kind": kind, "job": job_id, "game": game, "log": lp}
            log("slot %d: %s job %s started (pid %d)" % (slot, kind, job_id, p.pid))

    def stop(self):
        for r in self.running.values():
            try:
                os.killpg(r["p"].pid, signal.SIGTERM)
            except OSError:
                pass
        for r in self.running.values():
            try:
                r["p"].wait(timeout=120)
            except subprocess.TimeoutExpired:
                os.killpg(r["p"].pid, signal.SIGKILL)
            r["log"].close()

    def status(self):
        return " | ".join("slot %d %s %s" % (k, r["kind"], r["job"]) for k, r in sorted(self.running.items()))


def run_job(job_id, slot, kind, s=None):
    """What a slot's step runs."""
    s = s or settings()
    try:
        return run_fix(job_id, slot, s) if kind == "fix" else run_round(job_id, slot, s)
    except KeyboardInterrupt as e:
        log("job %s stopped: %s" % (job_id, e))
        return 143


# --- the check ------------------------------------------------------------------------------------
CHECK = r"""
import json, os, subprocess, sys, time
out, clone, game, start = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4] == "1"
real_home = sys.argv[5]
res = {}
def can_write(d):
    try:
        p = os.path.join(d, ".fixer_sandbox_probe"); open(p, "w").close(); os.remove(p); return True
    except OSError:
        return False
res["clone writable"] = can_write(clone)
res["out/host read-only"] = not can_write(os.path.join(out, "host", "proton"))
res["out/host/logs the job's own"] = can_write(os.path.join(out, "host", "logs"))
res["instance writable"] = can_write(os.path.join(out, "instances", game, os.environ["CAPTURE_INSTANCE"]))
res["~/.ssh hidden"] = not os.path.exists(os.path.join(real_home, ".ssh"))
res["main working copy hidden"] = not os.path.exists(os.path.join(os.path.dirname(clone), "game-capture-mod", "capture"))
res["capture pool hidden"] = not os.path.exists(os.path.join(out, "pool"))
res["GPU device"] = any(n.startswith("nvidia") for n in os.listdir("/dev"))
res["nested user namespace"] = subprocess.run(["unshare", "-Ur", "true"], capture_output=True, timeout=60).returncode == 0
sys.path.insert(0, clone)
from capture.host import proton
outside = int(sys.argv[6])                  # the check's parent, outside the job's Landlock domain
try:
    os.kill(outside, 0); res["no signal to a process outside"] = "FAIL: signal delivered"
except PermissionError:
    res["no signal to a process outside"] = True
except ProcessLookupError:
    res["no signal to a process outside"] = "FAIL: pid %d not found" % outside
try:
    open("/proc/%d/environ" % outside, "rb").read(); res["outside process's environment unreadable"] = "FAIL: read it"
except OSError:
    res["outside process's environment unreadable"] = True
try:
    os.listdir("/proc/%d/root/" % outside); res["outside process's root unreachable"] = "FAIL: listed it"
except OSError:
    res["outside process's root unreachable"] = True
NET = ("import socket\ntry:\n    socket.create_connection(('1.1.1.1', 53), 3); print('net')\nexcept OSError:\n    print('nonet')\n"
       "a = socket.socket(); a.bind(('127.0.0.1', 0)); a.listen(1)\nb = socket.create_connection(a.getsockname(), 3); print('lo')\n")
r = subprocess.run(proton._netless([sys.executable, "-c", NET]), capture_output=True, text=True, timeout=60)
res["no network under the offline wrapper, loopback up"] = True if r.stdout.split() == ["nonet", "lo"] else "FAIL: " + r.stdout + r.stderr
r = subprocess.run([sys.executable, "-c", NET], capture_output=True, text=True, timeout=60)
res["network outside the wrapper (the API)"] = True if r.stdout.split()[:1] == ["net"] else "FAIL: " + r.stdout + r.stderr
if start:
    from capture import adapters_registry
    from adapters.common import window
    t0 = time.time()
    a = adapters_registry.get(game)(None)
    try:
        a.ensure_ready(restart=True)
        res["game started"] = "in %.0f s" % (time.time() - t0)
        a.open()
        st = a.subject_state()
        res["subject_state"] = {k: st.get(k) for k in ("position", "clock", "title")}
        im = window.grab_screen()
        if im is not None:
            im.resize((1280, 720)).save(os.path.join(out, "probes", "fixer_check_%s.jpg" % game))
            res["screen"] = os.path.join(out, "probes", "fixer_check_%s.jpg" % game)
        a.close()
    except Exception as e:
        res["game started"] = False
        res["error"] = "%s: %s" % (type(e).__name__, e)
print("RESULT " + json.dumps(res))
"""


def check(game, slot=0, start=False, ask_claude=True, s=None):
    """Proves the fixers' sandbox on this node (run it inside a GPU step): what is writable, what is hidden,
    the GPU, nested namespaces (Xvfb's helper, offline Steam), optionally the game started in its instance
    and drivable, and a Claude answer from inside. Returns {name: (ok, detail)}."""
    s = s or settings()
    _enter_domain()                         # as a fix job does; the probe's outside process is our parent
    job_id = "check-%s-%s" % (game, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    jd = job_dir(job_id)
    os.makedirs(os.path.join(jd, "out", "probes"), exist_ok=True)
    job = {"id": job_id, "game": game, "round": int(qc.game_state(game).get("round") or 1), "branch": "check"}
    rec = prepare_instance(game, int(s["instance"]))
    before = hard_links(rec["game_dir"])
    clone = ensure_clone(clone_dir(slot))
    checkout(clone, "fix-check", "origin/master")
    probe = os.path.join(jd, "handoff", "check.py")
    os.makedirs(os.path.dirname(probe), exist_ok=True)
    with open(probe, "w") as f:
        f.write(CHECK)
    env = dict(os.environ, CAPTURE_INSTANCE=str(s["instance"]), CAPTURE_DISPLAY=":%d" % (int(s["display_base"]) + int(slot)))
    rw, ro = _sandbox_paths(job, s)
    py = os.path.join(clone, ".venv", "bin", "python")
    argv, inner = qc_sandbox.wrap_fixer([py, probe, qc_sandbox.real_out(), clone, game, "1" if start else "0",
                                         os.path.expanduser("~"), str(os.getppid())], env, clone=clone, job_dir=jd, rw=rw, ro=ro,
                                        cache=os.path.join(FIX, "cache", game))
    inner["PYTHONPATH"] = clone
    # output to a file, not a pipe: what the probe started (the game) outlives it and could hold a pipe open
    plog = os.path.join(jd, "handoff", "check.log")
    with open(plog, "wb") as f:
        subprocess.run(argv, env=inner, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, timeout=3600)
    text = open(plog, encoding="utf-8", errors="replace").read()
    res = {}
    for line in text.splitlines():
        if line.startswith("RESULT "):
            res = json.loads(line[7:])
    out = {"probe ran": (bool(res), text.strip()[-1500:] if not res else "")}
    for k, v in res.items():
        if k in ("subject_state", "screen", "error"):
            out[k] = (True, v)
        else:
            ok = v is True or (isinstance(v, str) and not v.startswith("FAIL"))
            out[k] = (ok, v if not isinstance(v, bool) else "")
    after = hard_links(rec["game_dir"])
    out["installed game's linked files unchanged"] = (before == after, "%d linked files" % len(before))
    if ask_claude:
        cmd = agent_command(dict(s, effort="low")) + ["Reply with the single word ok."]
        argv, inner = qc_sandbox.wrap_fixer(cmd, env, clone=clone, job_dir=jd, rw=rw, ro=ro)
        r = subprocess.run(argv, env=inner, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
        try:
            j = json.loads(r.stdout)
            ok = not j.get("is_error") and "ok" in str(j.get("result", "")).lower()
            detail = "answered %r, $%.4f" % (j.get("result"), j.get("total_cost_usd") or 0)
        except ValueError:
            ok, detail = False, (r.stdout + r.stderr).strip()[-400:]
        out["claude -p answers from inside"] = (ok, detail)
    qc_sandbox.cleanup(jd)
    return out


# --- status -------------------------------------------------------------------------------------
def status_text():
    st = load_state()
    rows = ["%-10s %-13s %-9s %s" % ("game", "stage", "round", "job")]
    for g, v in sorted(st["games"].items()):
        rows.append("%-10s %-13s %-9s %s" % (g, v.get("stage", "-"), qc.round_name(v["round"]) if v.get("round") else "-",
                                             v.get("job") or ""))
    waiting = [(g, v) for g, v in st["games"].items() if v.get("stage") in ("submitted", "failed", "round_failed", "nothing")]
    if waiting:
        rows += ["", "waiting for the master session:"]
        rows += ["  %s: %s (job %s)" % (g, v["stage"], v.get("job")) for g, v in sorted(waiting)]
    s = settings()
    nxt = candidates(s)
    rows += ["", "next: " + (", ".join("%s %s" % (k, g) for k, g, _ in nxt) or "nothing to do")]
    return "\n".join(rows)
