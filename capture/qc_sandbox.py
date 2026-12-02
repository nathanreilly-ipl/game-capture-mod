"""The QC reviewers' sandbox on Linux (docs/QC_LOOP.md, "The reviewers' sandbox"): each reviewer
process runs in bubblewrap, seeing only what a review needs.

- read-only: the system (/usr, /lib*, /bin, /etc), the repository, the round's data, uv and its
  Pythons, the claude install;
- writable: the round's feedback/ folder, a private /tmp, and the reviewer's own Claude config
  folder (out/qc/.sandbox/<game>-round-NN/claude, kept between passes so a pass can resume the
  session), with the real credentials file bound into it so a token refresh reaches the real file;
- its own user, PID, IPC and UTS namespaces: it cannot read another process's environment or working
  folder, nor signal one (checked on the CoreWeave nodes, 2026-12-02);
- the network is shared: the reviewer must reach the API, and bubblewrap cannot allow one host only.

The nodes have no system bwrap; the Steam Linux Runtime (out/host/runtime, which Proton already
uses) carries one, srt-bwrap (bubblewrap 0.13.1). It is not setuid, so the sandbox makes its own
user namespace. These nodes run in a container that overlays parts of /proc, and the kernel then
refuses a fresh /proc mount, so the node's /proc is bound instead (the namespaces above keep other
processes out of reach). `capture qc sandbox-check` proves all of it on the node it runs on.
"""
import os
import shutil
import sys

from . import paths

SRT_BWRAP = os.path.join("host", "runtime", "SteamLinuxRuntime_4", "pressure-vessel", "libexec",
                         "steam-runtime-tools-0", "srt-bwrap")
SYSTEM = ["/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc"]
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bwrap_path(s=None):
    """The bubblewrap program: the setting, then bwrap on PATH, then the Steam runtime's srt-bwrap."""
    if s and s.get("bwrap"):
        return s["bwrap"]
    found = shutil.which("bwrap")
    if found:
        return found
    p = os.path.realpath(os.path.join(paths.OUT, SRT_BWRAP))
    return p if os.path.exists(p) else None


def enabled(s, cmd_is_claude):
    """Whether reviewers run sandboxed: the setting `sandbox` (auto: on Linux, for the claude
    reviewer; a test's --agent-cmd runs as it is)."""
    mode = (s.get("sandbox") or "auto").lower()
    if mode == "none" or sys.platform == "win32":
        return False
    if mode == "bwrap":
        return True
    return cmd_is_claude


def sandbox_dir(root, game, rnd):
    return os.path.join(root, ".sandbox", "%s-round-%02d" % (game, int(rnd)))


def credentials():
    """The real Claude credentials file (the one the CLI refreshes)."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return os.path.join(base, ".credentials.json")


def _ro(path):
    return ["--ro-bind", path, path] if os.path.exists(path) else []


def wrap(cmd, env, *, round_dir, feedback_dir, sbx, s=None, extra_ro=()):
    """bwrap argv running cmd (argv list) with env (dict) in the sandbox. sbx: this reviewer's
    sandbox folder (made here). Returns (argv, env for the bwrap process)."""
    bwrap = bwrap_path(s)
    if not bwrap:
        raise RuntimeError("no bubblewrap: neither bwrap on PATH nor %s" % os.path.join(paths.OUT, SRT_BWRAP))
    home = os.path.join(sbx, "home")
    conf = os.path.join(sbx, "claude")
    for d in (home, conf):
        os.makedirs(d, exist_ok=True)
    cred_target = os.path.join(conf, ".credentials.json")
    if not os.path.exists(cred_target):
        open(cred_target, "w").close()            # the mount point for the real file
    exe = os.path.realpath(cmd[0])
    uv = shutil.which("uv") or os.path.join(os.path.expanduser("~"), ".local", "bin", "uv")
    uv_py = os.environ.get("UV_PYTHON_INSTALL_DIR") or os.path.join(os.path.expanduser("~"), ".local", "share", "uv", "python")
    argv = [bwrap, "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
            "--die-with-parent", "--new-session", "--bind", "/proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for p in SYSTEM:
        argv += _ro(p)
    argv += _ro(REPO)
    argv += ["--ro-bind", round_dir, round_dir, "--bind", feedback_dir, feedback_dir]
    argv += ["--bind", sbx, sbx]
    cred = credentials()
    if os.path.exists(cred):
        argv += ["--bind", cred, cred_target]
    argv += ["--ro-bind", exe, exe]                # at its own path: a program may find its files beside it
    if os.path.exists(uv):
        argv += ["--ro-bind", os.path.realpath(uv), "/opt/qc/bin/uv"]
    argv += _ro(uv_py)
    for p in extra_ro:
        argv += _ro(p)
    argv += ["--chdir", REPO, "--"]
    argv += [exe] + list(cmd[1:])
    keep = {k: v for k, v in env.items() if k.startswith("QC_") or k.lower() in ("http_proxy", "https_proxy", "no_proxy")}
    inner = dict(keep, PATH="/opt/qc/bin:%s:/usr/bin:/bin" % os.path.dirname(exe), HOME=home, CLAUDE_CONFIG_DIR=conf, SHELL="/bin/bash",
                 LANG="C.UTF-8", TMPDIR="/tmp", UV_NO_SYNC="1", UV_FROZEN="1", UV_CACHE_DIR="/tmp/uv-cache",
                 UV_PYTHON_DOWNLOADS="never", UV_PYTHON_INSTALL_DIR=uv_py, PYTHONDONTWRITEBYTECODE="1")
    return argv, inner


# --- the check ----------------------------------------------------------------------------------
PROBE = r"""
import os, sys
fb, repo, home_real = sys.argv[1], sys.argv[2], sys.argv[3]
def can_write(d):
    try:
        p = os.path.join(d, ".qc_sandbox_probe")
        open(p, "w").close(); os.remove(p); return True
    except OSError:
        return False
res = {"feedback writable": can_write(fb), "repo writable": can_write(repo),
       "home visible": os.path.exists(home_real), "data root visible": os.path.exists("/mnt/data"),
       "pid": os.getpid()}
try:
    open("/proc/%d/environ" % os.getppid()).read(); res["parent environ readable"] = True
except OSError:
    res["parent environ readable"] = False
print(res)
"""


def check(root, s=None, model="sonnet", ask_claude=True):
    """Proves the sandbox on this node: a probe that tries to write outside feedback/ and read what it
    should not, then (ask_claude) a one-line `claude -p` from inside. Returns {name: (ok, detail)}."""
    import subprocess
    import tempfile
    os.makedirs(os.path.join(root, ".sandbox"), exist_ok=True)
    rd = tempfile.mkdtemp(prefix="check-", dir=os.path.join(root, ".sandbox"))
    fb = os.path.join(rd, "feedback")
    os.makedirs(fb)
    sbx = os.path.join(rd, "sbx")
    out = {}
    py = os.path.realpath(sys.executable)
    probe = os.path.join(fb, "probe.py")
    with open(probe, "w") as f:
        f.write(PROBE)
    argv, env = wrap([py, probe, fb, REPO, os.path.expanduser("~/.ssh")], {}, round_dir=rd, feedback_dir=fb, sbx=sbx, s=s,
                     extra_ro=[os.path.dirname(os.path.dirname(py)), os.path.realpath(sys.prefix)])
    r = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120)
    try:
        res = eval(r.stdout.strip().splitlines()[-1], {}, {})
    except Exception:
        res = {}
    out["probe ran"] = (bool(res), (r.stdout + r.stderr).strip()[-300:])
    out["feedback/ writable"] = (res.get("feedback writable") is True, "")
    out["repository read-only"] = (res.get("repo writable") is False, "")
    out["~/.ssh hidden"] = (res.get("home visible") is False, "")
    out["other processes' environment unreadable"] = (res.get("parent environ readable") is False, "")
    if ask_claude:
        from . import qc
        claude = qc._claude(qc.settings())
        cmd = [claude, "-p", "--model", model, "--output-format", "json", "--strict-mcp-config", "Reply with the single word ok."]
        argv, env = wrap(cmd, {}, round_dir=rd, feedback_dir=fb, sbx=sbx, s=s)
        r = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
        try:
            import json
            j = json.loads(r.stdout)
            ok = not j.get("is_error") and "ok" in str(j.get("result", "")).lower()
            detail = "answered %r, $%.4f" % (j.get("result"), j.get("total_cost_usd") or 0)
        except ValueError:
            ok, detail = False, (r.stdout + r.stderr).strip()[-300:]
        out["claude -p answers from inside"] = (ok, detail)
    shutil.rmtree(rd, ignore_errors=True)
    return out
