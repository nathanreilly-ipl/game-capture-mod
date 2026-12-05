"""The QC fixers without a game or an agent (capture/qc_fix.py), on a throwaway git repository with a bare
origin standing in for the main repository and GitHub.

    uv run --project . python tests/test_qc_fix.py

1. The queue: two reviewed games with open findings, the one reviewed first first; a held game and one
   already fixed at its round are left out.
2. A fix confined to adapters/<game>/: the merge gate rebases it onto a master that moved meanwhile,
   fast-forwards master, pushes it, applies the triage and notes; the game's round job is next in line.
3. A fix touching shared code waits for the master session (fix_ready); deny sends it back first in line
   with its note; approve --merged records a merge made by hand.
4. The hand-off check: a missing triage line and an unknown id are problems; no commits at all is
   "nothing" (triage applied, no round job).
5. A host restart: a fix job left running resumes first, its uncommitted work committed and pushed on its
   branch; a round job left running runs again.
6. The fixers' sandbox command line: the job's own out/ at out/'s real path, the shared parts read-only
   (out/host entry by entry, its logs/ the job's own), the repository's out link, the clone writable, the
   main working copy absent; bubblewrap inside capture/landlock.py, no PID namespace.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="test_qc_fix_")
os.environ["CAPTURE_OUT"] = os.path.join(TMP, "out")
os.makedirs(os.environ["CAPTURE_OUT"])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from capture import config, qc, qc_fix, qc_sandbox  # noqa: E402
from capture.util import write_json  # noqa: E402


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, text=True)
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout.strip()


def commit(cwd, path, text, msg):
    p = os.path.join(cwd, path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)
    git(cwd, "add", path)
    git(cwd, "commit", "-q", "-m", msg)
    return git(cwd, "rev-parse", "HEAD")


def make_repo():
    origin = os.path.join(TMP, "origin.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", origin], check=True)
    repo = os.path.join(TMP, "projects", "capture")
    os.makedirs(repo)
    git(repo, "init", "-q", "-b", "master")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.com")
    commit(repo, "adapters/gameA/adapter.py", "A = 1\n", "init")
    commit(repo, "adapters/gameB/adapter.py", "B = 1\n", "gameB")
    git(repo, "remote", "add", "origin", origin)
    git(repo, "push", "-q", "origin", "master")
    return repo, origin


def reviewed(game, rnd, at, findings):
    os.makedirs(qc.feedback_dir(game, rnd), exist_ok=True)
    write_json(os.path.join(qc.round_dir(game, rnd), "manifest.json"), {"game": game, "round": rnd, "takes": []})
    qc._update(game, state="reviewed", round=rnd, finished_at=at)
    led = qc.load_ledger(game)
    for fid in findings:
        led["findings"][fid] = {"id": fid, "game": game, "source": "agent", "first_round": rnd, "last_round": rnd,
                                "what": "a fault", "history": [{"round": rnd, "source": "agent", "kind": "new"}]}
    os.makedirs(os.path.dirname(qc.ledger_path(game)), exist_ok=True)
    write_json(qc.ledger_path(game), led)


def fixer(job_id, slot, files, triage, notes=None):
    """What a fixer leaves: commits on its branch in its slot's clone, a hand-off, a result."""
    job = qc_fix.load_state()["jobs"][job_id]
    clone = qc_fix.ensure_clone(qc_fix.clone_dir(slot))
    again = bool(job.get("attempts"))
    head = qc_fix.checkout(clone, job["branch"], None if again else "origin/master")
    qc_fix.set_job(job_id, slot=slot, attempts=int(job.get("attempts") or 0) + 1, base=job.get("base") or head)
    for path, text in files.items():
        commit(clone, path, text, "fix: %s" % path)
    h = {"summary": "fixed it", "triage": triage, "notes": notes or {}, "changes_since_last_round": "a fix"}
    os.makedirs(os.path.join(qc_fix.job_dir(job_id), "handoff"), exist_ok=True)
    write_json(os.path.join(qc_fix.job_dir(job_id), "handoff", "handoff.json"), h)
    qc_fix.set_job(job_id, state="finished", result={"exit": 0, "commits": len(files), "uncommitted": [],
                                                      "linked_files_changed": []})


def events(kind):
    return [p for p in qc.pending_events() if "_%s_" % kind in os.path.basename(p)]


def main():
    repo, origin = make_repo()
    qc_fix.REPO = repo
    s = qc_fix.settings(gate_tests=False)

    # 1
    reviewed("gameA", 1, "2026-12-03T10:00:00", ["gameA-001", "gameA-002"])
    reviewed("gameB", 3, "2026-12-03T09:00:00", ["gameB-010"])
    reviewed("gameC", 2, "2026-12-03T08:00:00", ["gameC-001"])
    reviewed("gameD", 1, "2026-12-03T07:00:00", [])
    config.set_section("qc_fix", hold=["gameC"])
    s = qc_fix.settings(gate_tests=False)
    got = qc_fix.candidates(s)
    assert got == [("fix", "gameB", None), ("fix", "gameA", None)], got
    print("1 ok: queue %s (gameC held, gameD without open findings)" % [g for _, g, _ in got])

    # 2
    ja = qc_fix.new_fix_job("gameA", s)
    assert qc_fix.load_state()["games"]["gameA"]["stage"] == "fixing"
    assert qc_fix.candidates(s, busy={"gameA"}) == [("fix", "gameB", None)]
    fixer(ja, 1, {"adapters/gameA/adapter.py": "A = 2\n"},
          [{"id": "gameA-001", "status": "fixed", "note": "held the clock", "numbers": "0.4 -> 0.01"},
           {"id": "gameA-002", "status": "not_a_fault", "note": "a real shadow"}],
          notes={"gameA-loc-001": ["a pole in camera 3"]})
    moved = commit(repo, "README.md", "readme\n", "docs: meanwhile on master")
    out = qc_fix.after_fix(ja, s, log=lambda *a: None)
    assert out == "merged", out
    log_ = git(repo, "log", "--format=%s", "master")
    assert log_.splitlines()[0] == "fix: adapters/gameA/adapter.py" and moved in git(repo, "rev-list", "master"), log_
    assert git(origin, "rev-parse", "master") == git(repo, "rev-parse", "master")
    led = qc.load_ledger("gameA")["findings"]
    assert led["gameA-001"]["triage"]["status"] == "fixed" and "0.4 -> 0.01" in led["gameA-001"]["triage"]["note"]
    assert json.load(open(os.path.join(qc.ROOT, "gameA", "notes.json")))["gameA-loc-001"] == ["a pole in camera 3"]
    st = qc_fix.load_state()["games"]["gameA"]
    assert st["stage"] == "merged" and st["fixed_round"] == 1
    assert qc_fix.candidates(s)[0] == ("round", "gameA", ja), qc_fix.candidates(s)
    assert events("fix_merged")
    print("2 ok: confined fix rebased over a moved master, fast-forwarded, pushed, triage and notes applied; round job first")

    # 3
    jb = qc_fix.new_fix_job("gameB", s)
    fixer(jb, 2, {"adapters/gameB/adapter.py": "B = 2\n", "capture/shared.py": "S = 1\n"},
          [{"id": "gameB-010", "status": "fixed", "note": "shared fix"}])
    assert qc_fix.after_fix(jb, s, log=lambda *a: None) == "submitted"
    assert git(repo, "rev-parse", "--verify", "-q", "refs/heads/" + qc_fix.branch_name("gameB", 3))
    ev = [json.load(open(p)) for p in events("fix_ready")]
    assert ev and ev[-1]["job"] == jb and "capture/shared.py" in ev[-1]["files"], ev
    qc_fix.deny(jb, "keep the shared change behind a setting")
    assert qc_fix.candidates(s)[:2] == [("round", "gameA", ja), ("fix", "gameB", jb)], qc_fix.candidates(s)
    fixer(jb, 3, {"capture/shared.py": "S = 2  # behind a setting\n"},
          [{"id": "gameB-010", "status": "fixed", "note": "behind a setting"}])
    assert qc_fix.after_fix(jb, s, log=lambda *a: None) == "submitted"
    commits = git(repo, "log", "--format=%s", "master.." + qc_fix.branch_name("gameB", 3)).splitlines()
    assert len(commits) == 3, commits           # the denied attempt's commits kept, the new one on top
    git(repo, "merge", "-q", "--no-ff", "-m", "merge gameB fix", qc_fix.branch_name("gameB", 3))
    assert qc_fix.approve(jb, note="reviewed", merged_sha="HEAD") == "merged"
    assert qc_fix.load_state()["games"]["gameB"]["stage"] == "merged"
    print("3 ok: shared change waited (fix_ready), denied back first in line on its branch, approved as merged by hand")

    # 4
    reviewed("gameE", 1, "2026-12-03T11:00:00", ["gameE-001", "gameE-002"])
    je = qc_fix.new_fix_job("gameE", s)
    fixer(je, 1, {}, [{"id": "gameE-001", "status": "open", "note": "not found"}, {"id": "gameX-9", "status": "fixed"}])
    h, probs = qc_fix.read_handoff(qc_fix.load_state()["jobs"][je])
    assert any("gameE-002" in p for p in probs) and any("gameX-9" in p for p in probs), probs
    assert qc_fix.after_fix(je, s, log=lambda *a: None) == "nothing"
    assert qc_fix.load_state()["games"]["gameE"]["stage"] == "nothing" and events("fix_nothing")
    assert ("fix", "gameE", None) not in qc_fix.candidates(s)
    print("4 ok: hand-off problems listed; no commits -> nothing (no round job)")

    # 5
    qc_fix.set_game("gameA", stage="rounding", job=ja)
    reviewed("gameF", 1, "2026-12-03T12:00:00", ["gameF-001"])
    jf = qc_fix.new_fix_job("gameF", s)
    bf = qc_fix.load_state()["jobs"][jf]["branch"]
    cf = qc_fix.ensure_clone(qc_fix.clone_dir(5))                  # the slot it ran on: work not committed
    qc_fix.checkout(cf, bf, "origin/master")
    with open(os.path.join(cf, "adapters", "gameF_wip.py"), "w") as f:
        f.write("W = 1\n")
    qc_fix.set_job(jf, state="running", session_id="abc", attempts=1, slot=5)
    qc_fix.Fixers(s)
    st = qc_fix.load_state()["games"]
    assert st["gameA"]["stage"] == "merged" and st["gameF"]["stage"] == "denied", st
    assert git(repo, "show", "%s:adapters/gameF_wip.py" % bf) == "W = 1"   # kept on its branch in the main repo
    c = qc_fix.candidates(s)
    assert ("round", "gameA", ja) in c and ("fix", "gameF", jf) in c
    cmd = qc_fix.step_command(dict(s, jobid="123"), 2, "fix", jf)
    assert cmd[:2] == ["srun", "--jobid=123"] and cmd[cmd.index("-n") + 1] == "1" and "--gres=gpu:1" in cmd, cmd
    print("5 ok: after a host restart the round job runs again and the interrupted fix resumes first, its uncommitted work "
          "kept on its branch in the main repository; a step is one task")

    # 6
    clone = qc_fix.ensure_clone(qc_fix.clone_dir(7))
    jd = qc_fix.job_dir(jf)
    real = qc_sandbox.real_out()
    os.makedirs(os.path.join(real, "host", "proton"), exist_ok=True)
    os.makedirs(os.path.join(real, "host", "logs"), exist_ok=True)
    argv, env = qc_sandbox.wrap_fixer(["/bin/true"], {"CAPTURE_INSTANCE": "50", "HOME": "/x", "AWS_SECRET": "s"},
                                      clone=clone, job_dir=jd, rw=[os.path.join(real, "instances", "gameF", "50")],
                                      ro=[qc.ledger_path("gameF")], s={"bwrap": "/usr/bin/bwrap"})
    pairs = [(argv[i], argv[i + 1], argv[i + 2]) for i in range(len(argv) - 2) if argv[i].startswith("--")]
    assert ("--bind", os.path.join(jd, "out"), real) in pairs
    assert ("--ro-bind", os.path.join(real, "host", "proton"), os.path.join(real, "host", "proton")) in pairs
    assert not any(t == os.path.join(real, "host", "logs") for t in argv), "out/host/logs is bound"
    assert os.path.isdir(os.path.join(jd, "out", "host", "logs"))
    assert argv[2].endswith(os.path.join("capture", "landlock.py")) and argv[3] == "--" and argv[4] == "/usr/bin/bwrap"
    assert "--unshare-pid" not in argv and "--unshare-user" in argv
    assert ("--bind", qc_sandbox.job_tmp(jd), "/tmp") in pairs           # one /tmp for all the job's passes
    assert env["PRESSURE_VESSEL_VARIABLE_DIR"] == os.path.join(real, "host", qc_sandbox.PV_VAR)
    tmp = qc_sandbox.job_tmp(jd)
    qc_sandbox.cleanup(jd)
    assert not os.path.exists(tmp) and not os.path.exists(os.path.join(jd, "out", "host", qc_sandbox.PV_VAR))
    assert ("--symlink", real, os.path.join(qc_sandbox.REPO, "out")) in pairs
    assert ("--bind", clone, clone) in pairs
    assert not any(t == qc_sandbox.REPO for t in argv), "the main working copy is bound"
    assert env["CAPTURE_OUT"] == real and env["CAPTURE_INSTANCE"] == "50" and "AWS_SECRET" not in env
    print("6 ok: sandbox binds the job's out/ at out/'s real path, out/host read-only but its logs, the clone, not the main "
          "copy; Landlock around bubblewrap, no PID namespace")

    # 7: an expired Claude login is told apart from other failures, and the fixers' installed files from the rest
    outs = {"expired": {"is_error": True, "result": "Failed to authenticate: this login reached its time limit and cannot "
                                                    "be renewed. Run `claude auth login` to sign in again"},
            "api": {"is_error": True, "result": "API Error: 500"}, "fine": {"is_error": False, "result": "done"}}
    seen = {}
    for k, v in outs.items():
        p = os.path.join(TMP, "out_%s.json" % k)
        with open(p, "w") as f:
            json.dump(v, f)
        seen[k] = qc_fix.login_failed(p)
    assert seen == {"expired": True, "api": False, "fine": False}, seen
    inst = qc_fix.installed_changes(["adapters/w/ws/capture_mod.ws", "adapters/c/lua/jobs/cam_session.lua", "adapters/c/adapter.py",
                                     "adapters/c/lua/capture_mod/init.lua", "adapters/d/plugin/src/hook.cpp", "adapters/g/install.py"])
    assert inst == ["adapters/w/ws/capture_mod.ws", "adapters/c/lua/capture_mod/init.lua", "adapters/d/plugin/src/hook.cpp",
                    "adapters/g/install.py"], inst
    print("7 ok: an expired login found in the agent's output; install_changed for installed scripts, not session jobs")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("all ok")
