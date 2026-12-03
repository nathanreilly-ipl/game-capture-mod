"""Runs a command with no network: a new user namespace (the same user id mapped onto itself) and a new
network namespace with only loopback up. What srt-bwrap --unshare-user --unshare-net does for an
offline Steam client (proton._netless), for where bubblewrap cannot do it: inside a sandbox that has a
PID namespace of its own but the node's /proc (the QC fixers' sandbox; the containers of the CoreWeave
nodes refuse a fresh /proc). bubblewrap writes its child's uid_map through /proc/<pid>, a pid of the
sandbox's namespace that the node's /proc does not know, and hangs; this writes /proc/self, which is
always right. Linux only (os.unshare: Python 3.12+).

    python -m capture.host.netless -- <command> [args...]
"""
import fcntl
import os
import socket
import struct
import sys

SIOCGIFFLAGS, SIOCSIFFLAGS, IFF_UP = 0x8913, 0x8914, 0x1


def loopback_up():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        ifr = struct.pack("16sH22x", b"lo", 0)
        flags = struct.unpack("16sH22x", fcntl.ioctl(s, SIOCGIFFLAGS, ifr))[1]
        fcntl.ioctl(s, SIOCSIFFLAGS, struct.pack("16sH22x", b"lo", flags | IFF_UP))
    finally:
        s.close()


def enter():
    uid, gid = os.getuid(), os.getgid()
    os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET)
    with open("/proc/self/setgroups", "w") as f:
        f.write("deny")
    with open("/proc/self/uid_map", "w") as f:
        f.write("%d %d 1" % (uid, uid))
    with open("/proc/self/gid_map", "w") as f:
        f.write("%d %d 1" % (gid, gid))
    loopback_up()


def main(argv):
    if argv and argv[0] == "--":
        argv = argv[1:]
    if not argv:
        raise SystemExit("usage: python -m capture.host.netless -- <command> [args...]")
    enter()
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    main(sys.argv[1:])
