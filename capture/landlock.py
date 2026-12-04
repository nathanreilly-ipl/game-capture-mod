"""Runs a command in a Landlock domain that keeps it from other processes: it cannot signal a process
outside the domain, nor connect to an abstract Unix socket made outside it, and (Landlock's own rule for
every domain) cannot ptrace one, which also closes /proc/<pid>/{environ,root,cwd,fd,mem} of processes
outside. Files are not restricted here (bubblewrap does that). The QC fixers' sandbox
(capture/qc_sandbox.py wrap_fixer) runs in one, in place of a PID namespace of its own (a fix job enters
it once, so that every pass of its fixer shares one domain with the game a pass left running):
on the CoreWeave nodes bubblewrap cannot run nested inside one (the node's /proc, bound in, does not
know the namespace's pids; the Steam runtime's container needs that nesting). Needs Landlock ABI 6
(Linux 6.12) for the scopes; the nodes have ABI 8 (2026-12-04).

    python capture/landlock.py -- <command> [args...]
    python capture/landlock.py --abi            # prints the kernel's Landlock ABI (0: none)
"""
import ctypes
import os
import struct
import sys

SYS_CREATE_RULESET, SYS_RESTRICT_SELF = 444, 446          # x86_64 and arm64 alike
CREATE_RULESET_VERSION = 1
SCOPE_ABSTRACT_UNIX_SOCKET, SCOPE_SIGNAL = 0x1, 0x2
PR_SET_NO_NEW_PRIVS = 38
MIN_ABI = 6
MARK = "CAPTURE_LANDLOCKED"         # set by restrict_self, inherited by what this process starts


def _libc():
    return ctypes.CDLL(None, use_errno=True)


def abi():
    """The kernel's Landlock ABI version, 0 where there is none."""
    if not sys.platform.startswith("linux"):
        return 0
    n = _libc().syscall(SYS_CREATE_RULESET, None, 0, CREATE_RULESET_VERSION)
    return n if n > 0 else 0


def restrict_self():
    """This process and everything it starts from now on: in a domain scoped as the docstring says."""
    v = abi()
    if v < MIN_ABI:
        raise OSError("Landlock ABI %d here; the scopes need %d" % (v, MIN_ABI))
    libc = _libc()
    attr = struct.pack("QQQ", 0, 0, SCOPE_ABSTRACT_UNIX_SOCKET | SCOPE_SIGNAL)
    buf = ctypes.create_string_buffer(attr, len(attr))
    fd = libc.syscall(SYS_CREATE_RULESET, buf, len(attr), 0)
    if fd < 0:
        raise OSError(ctypes.get_errno(), "landlock_create_ruleset")
    try:
        if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS)")
        if libc.syscall(SYS_RESTRICT_SELF, fd, 0) != 0:
            raise OSError(ctypes.get_errno(), "landlock_restrict_self")
    finally:
        os.close(fd)
    os.environ[MARK] = "1"


def active():
    """Whether this process was put in such a domain by restrict_self (its mark in the environment)."""
    return os.environ.get(MARK) == "1"


def main(argv):
    if argv[:1] == ["--abi"]:
        print(abi())
        return
    if argv[:1] == ["--"]:
        argv = argv[1:]
    if not argv:
        raise SystemExit("usage: python capture/landlock.py -- <command> [args...]")
    restrict_self()
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    main(sys.argv[1:])
