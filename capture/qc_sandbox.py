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

The QC fixers' sandbox (wrap_fixer; docs/QC_LOOP.md, "Fixers"): a fixer is a Claude session that runs
its game, so it gets more than a reviewer, and still only what a fix needs:

- writable: its clone of the repository (its branch, its .venv), its game's instance
  (out/instances/<game>/<k>: game folder and Proton prefix), its job folder's own out/ (takes,
  probes, logs it makes), its hand-off folder, its Claude config folder and home, a private /tmp;
- read-only: the system, /sys, the GPU device nodes (the Slurm step's cgroup lets one GPU through),
  out/host (Proton, the Steam runtime, Xvfb, the NVIDIA driver files), out/config.json,
  out/locations, the QC round it fixes with the game's ledger and notes, the takes that round was
  built from, the main repository's git objects (its clone borrows them), the camera-rig
  repository, uv and its Pythons, the conda environment (ffmpeg), the claude install;
- not there: the rest of out/ (other games, other fixers' instances, the capture pool, the QC
  site), the main repository's working copy and refs, the rest of home (~/.ssh, ~/.aws, git
  credentials, other projects), the Slurm socket;
- the out/ it sees sits at out/'s real path, and the repository's out link points there, so the
  Proton prefix's symlinks into out/host and the instance's paths resolve as outside;
- its own user, IPC and UTS namespaces, but no PID namespace: the game's Steam runtime container
  nests bubblewrap, and bubblewrap inside a PID namespace looks its child up in /proc by the
  namespace's pid, which the node's /proc does not know (pressure-vessel hung there, 2026-12-04).
  In its place a Landlock domain (capture/landlock.py) around the whole sandbox: no signal to a
  process outside it, no ptrace of one (so no /proc/<pid>/environ, root, cwd, fd of one), no abstract
  Unix socket made outside it (another fixer's X server). It can list the node's processes and their
  command lines. What it leaves running dies with its Slurm step.
"""
import glob
import os
import shutil
import sys

from . import landlock, paths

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


GPU_DEVICES = ("/dev/nvidia*", "/dev/nvidia-caps", "/dev/dri")
KEEP_ENV = ("CUDA_", "NVIDIA_", "__GL", "VK_", "DXVK_", "VKD3D_", "PROTON_", "WINE", "QC_", "CAPTURE_")


PV_VAR = "pv-var"


def real_out():
    return os.path.realpath(paths.OUT)


def job_tmp(job_dir):
    """The fix job's /tmp: node-local, one for all its passes (the X server's and wineserver's sockets
    of a game a pass left running are found by the next), removed by cleanup()."""
    d = "/tmp/qcfix-%d-%s" % (os.getuid(), os.path.basename(os.path.normpath(job_dir)))
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def cleanup(job_dir):
    """What a fix job's sandbox leaves that nobody needs after it: its /tmp, the Steam runtime's copy."""
    for d in (job_tmp(job_dir), os.path.join(job_dir, "out", "host", PV_VAR)):
        shutil.rmtree(d, ignore_errors=True)


def wrap_fixer(cmd, env, *, clone, job_dir, rw=(), ro=(), cache=None, s=None):
    """bwrap argv running cmd for a QC fixer (see the module's docstring). job_dir: the fix job's
    folder under out/qc/fix/ (its out/, handoff/, claude/ and home/ are made here); rw/ro: further
    real paths (the game's instance; the round, ledger, notes and takes); cache: a folder kept
    between jobs for shader caches (bound as the fixer's ~/.cache). Returns (argv, env)."""
    bwrap = bwrap_path(s)
    if not bwrap:
        raise RuntimeError("no bubblewrap: neither bwrap on PATH nor %s" % os.path.join(paths.OUT, SRT_BWRAP))
    if landlock.abi() < landlock.MIN_ABI:
        raise RuntimeError("Landlock ABI %d here: the fixers' sandbox needs %d (signal scoping)" % (landlock.abi(), landlock.MIN_ABI))
    out = real_out()
    view, handoff, conf, home = (os.path.join(job_dir, n) for n in ("out", "handoff", "claude", "home"))
    for d in (view, handoff, conf, home):
        os.makedirs(d, exist_ok=True)
    cred_target = os.path.join(conf, ".credentials.json")
    if not os.path.exists(cred_target):
        open(cred_target, "w").close()
    exe = os.path.realpath(cmd[0])
    uv = shutil.which("uv") or os.path.join(os.path.expanduser("~"), ".local", "bin", "uv")
    uv_py = os.environ.get("UV_PYTHON_INSTALL_DIR") or os.path.join(os.path.expanduser("~"), ".local", "share", "uv", "python")
    from .host import proton
    conda = os.path.realpath(proton.env_dir())
    # no PID namespace of its own: bubblewrap nested in one cannot work with the node's /proc (the
    # game's Steam runtime container nests it); a Landlock domain (capture/landlock.py) keeps other
    # processes out of reach: the fix job's own (run_fix enters it once for all passes), else one here
    tmp = job_tmp(job_dir)
    argv = [] if landlock.active() else [os.path.realpath(sys.executable), "-I", os.path.join(REPO, "capture", "landlock.py"), "--"]
    argv += [bwrap, "--unshare-user", "--unshare-ipc", "--unshare-uts",
             "--die-with-parent", "--new-session", "--bind", "/proc", "/proc", "--dev", "/dev", "--bind", tmp, "/tmp",
             "--tmpfs", "/dev/shm"]
    for pat in GPU_DEVICES:
        for p in sorted(glob.glob(pat)):
            argv += ["--dev-bind", p, p]
    for p in SYSTEM + ["/sys"]:
        argv += _ro(p)
    # out/ at its real path: the job's own folder, with the shared parts bound in read-only
    argv += ["--bind", view, out]
    # out/host entry by entry, but its logs/ (Proton's logs): the job's own, a folder of its view. No
    # bind under a read-only bind: bubblewrap failed one there now and then on node 209-069 (2026-12-04)
    host = os.path.join(out, "host")
    os.makedirs(os.path.join(view, "host", "logs"), exist_ok=True)
    for n in sorted(os.listdir(host)) if os.path.isdir(host) else ():
        if n != "logs":
            argv += _ro(os.path.join(host, n))
    for n in ("config.json", "locations"):
        argv += _ro(os.path.join(out, n))
    # the Steam runtime's container (pressure-vessel) locks its runtime's files/.ref read-write, and
    # copies the runtime at each start into its variable folder: the lock file writable (empty; the
    # only shared file a fixer can write besides its instance's links), the folder the job's own
    for ref in sorted(glob.glob(os.path.join(host, "runtime", "*", "*", "files", ".ref"))):
        argv += ["--bind", ref, ref]
    pv_var = os.path.join(view, "host", PV_VAR)
    os.makedirs(pv_var, exist_ok=True)
    for p in rw:
        argv += ["--bind", p, p]
    for p in ro:
        argv += _ro(p)
    for d in (handoff, conf, home):
        argv += ["--bind", d, d]
    if cache:
        os.makedirs(cache, exist_ok=True)
        argv += ["--bind", cache, os.path.join(home, ".cache")]
    # the repository's out link (Proton prefixes link into out/host through it), and its git objects
    argv += ["--symlink", out, os.path.join(REPO, "out")]
    argv += _ro(os.path.join(REPO, ".git", "objects"))
    argv += ["--bind", clone, clone]
    cred = credentials()
    if os.path.exists(cred):
        argv += ["--bind", cred, cred_target]
    argv += ["--ro-bind", exe, exe]
    if os.path.exists(uv):
        argv += ["--ro-bind", os.path.realpath(uv), "/opt/qc/bin/uv"]
    argv += _ro(uv_py)
    argv += _ro(conda)
    argv += ["--chdir", clone, "--"]
    # a program of the clone (its .venv's python) runs by its own path: resolving the link would leave the venv
    inside = os.path.abspath(cmd[0]).startswith(os.path.abspath(clone) + os.sep)
    argv += [os.path.abspath(cmd[0]) if inside else exe] + list(cmd[1:])
    keep = {k: v for k, v in env.items() if k.startswith(KEEP_ENV) or k.lower() in ("http_proxy", "https_proxy", "no_proxy")}
    inner = dict(keep, PATH="/opt/qc/bin:%s:%s:/usr/bin:/bin" % (os.path.dirname(exe), os.path.join(conda, "bin")),
                 HOME=home, CLAUDE_CONFIG_DIR=conf, SHELL="/bin/bash", LANG="C.UTF-8", TMPDIR="/tmp",
                 CAPTURE_OUT=out, CAPTURE_ENV=conda, PRESSURE_VESSEL_VARIABLE_DIR=os.path.join(out, "host", PV_VAR),
                 UV_NO_SYNC="1", UV_FROZEN="1", UV_OFFLINE="1",
                 UV_CACHE_DIR="/tmp/uv-cache", UV_PYTHON_DOWNLOADS="never", UV_PYTHON_INSTALL_DIR=uv_py)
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
outside = int(sys.argv[4])      # the check's own process, outside the sandbox (getppid() here is 0)
try:
    open("/proc/%d/environ" % outside).read(); res["outside environ readable"] = True
except OSError:
    res["outside environ readable"] = False
try:
    os.kill(outside, 0); res["outside signalled"] = True
except OSError:
    res["outside signalled"] = False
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
    argv, env = wrap([py, probe, fb, REPO, os.path.expanduser("~/.ssh"), str(os.getpid())], {}, round_dir=rd, feedback_dir=fb, sbx=sbx, s=s,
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
    out["an outside process's environment unreadable"] = (res.get("outside environ readable") is False, "")
    out["no signal to an outside process"] = (res.get("outside signalled") is False, "")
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
