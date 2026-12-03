"""Compile-checks every Lua file of the adapters (adapters/*/lua/**/*.lua) on Linux, with the system's luac
(-p: parse only, nothing run). The Windows check (adapters/rdr2/scripts/check_lua.ps1) uses RedLua's own
LuaJIT; luac here is Lua 5.3 (CoreWeave nodes, 2026-12-03), which reads LuaJIT's 5.1 syntax but also
accepts a few things LuaJIT does not (integer division //, bit operators), so a pass here is necessary,
not sufficient. Exit 1 on any error, 0 when luac is missing (said so).

    uv run --project . python tools/check_lua.py
"""
import glob
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    luac = shutil.which("luac") or shutil.which("luac5.1") or shutil.which("luac5.3")
    files = sorted(glob.glob(os.path.join(ROOT, "adapters", "**", "*.lua"), recursive=True))
    if not luac:
        print("no luac on this machine: %d Lua files not checked" % len(files))
        return 0
    bad = 0
    for f in files:
        r = subprocess.run([luac, "-p", "-o", os.devnull, f], capture_output=True, text=True)
        if r.returncode != 0:
            bad += 1
            print("FAIL %s: %s" % (os.path.relpath(f, ROOT), (r.stderr or r.stdout).strip()))
    print("%d Lua files, %d failed (%s)" % (len(files), bad, luac))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
