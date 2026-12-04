#!/usr/bin/env python3
"""bubblewrap for pressure-vessel (the Steam runtime's container) inside a sandbox that has a PID
namespace of its own but the node's /proc (the QC fixers' sandbox, capture/qc_sandbox.py wrap_fixer).

There, bubblewrap cannot make its user namespace: it writes the new process's uid_map through
/proc/<pid> with a pid of the sandbox's namespace, which the node's /proc does not know, and hangs. This
stand-in (PRESSURE_VESSEL_BWRAP, set by capture/host/proton.py where /proc is foreign) makes the user
namespace itself through /proc/self, the user mapped to root in it so bubblewrap has the capabilities it
needs without one of its own, and runs the real bubblewrap (the Steam runtime's srt-bwrap) with
--unshare-user taken out of its arguments (pressure-vessel passes them on a file descriptor, --args N).
CAPTURE_PV_BWRAP_LOG=<file> writes the arguments there. Linux, Python 3.12+ (os.unshare).
"""
import os
import sys


def _read_fd(fd):
    data = b""
    while True:
        chunk = os.read(fd, 1 << 16)
        if not chunk:
            break
        data += chunk
    os.close(fd)
    return [a.decode("utf-8", "surrogateescape") for a in data.split(b"\0") if a != b""] if data else []


def expand(argv):
    """bubblewrap's argument list with every --args N read in."""
    out, i = [], 0
    while i < len(argv):
        if argv[i] == "--args" and i + 1 < len(argv):
            out += expand(_read_fd(int(argv[i + 1])))
            i += 2
            continue
        out.append(argv[i])
        i += 1
    return out


def filtered(args):
    """Without --unshare-user (and --unshare-user-try), the one thing bubblewrap cannot do here."""
    return [a for a in args if a not in ("--unshare-user", "--unshare-user-try")]


def enter_userns():
    uid, gid = os.getuid(), os.getgid()
    os.unshare(os.CLONE_NEWUSER)
    with open("/proc/self/setgroups", "w") as f:
        f.write("deny")
    with open("/proc/self/uid_map", "w") as f:
        f.write("0 %d 1" % uid)
    with open("/proc/self/gid_map", "w") as f:
        f.write("0 %d 1" % gid)


def main():
    real = os.environ["CAPTURE_PV_BWRAP_REAL"]
    args = filtered(expand(sys.argv[1:]))
    log = os.environ.get("CAPTURE_PV_BWRAP_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write("\n".join(args) + "\n=====\n")
    enter_userns()
    os.execv(real, [real] + args)


if __name__ == "__main__":
    main()
