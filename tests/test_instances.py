"""Game instances without a game (capture/host/instances.py; from the capture pool's tests, test 9).

    uv run --project . python tests/test_instances.py

1. An instance of a game folder: big files hard links, small ones copies with paths rewritten, a big file the
   game writes copied; a second prepare copies nothing. The prefix's links into the installed game (a Steam
   library) lead to the instance's game folder; its Steam app manifests are copied again when they differ.
2. Under CAPTURE_INSTANCE, config.game() hands out the instance's game folder and prefix and no display of its
   own; installed_game() keeps the installed ones.
"""
import json
import os
import shutil
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix="test_instances_")
os.environ["CAPTURE_OUT"] = os.path.join(TMP, "out")
os.environ.pop("CAPTURE_INSTANCE", None)
os.makedirs(os.environ["CAPTURE_OUT"])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from capture import config  # noqa: E402
from capture.host import instances  # noqa: E402


def main():
    # 1
    base = os.path.join(TMP, "game")
    os.makedirs(os.path.join(base, "bin"))
    big = os.path.join(base, "data.archive")
    with open(big, "wb") as f:
        f.write(b"\0" * (instances.SMALL_BYTES + 10))
    os.utime(big, (time.time() - 86400 * 3, time.time() - 86400 * 3))
    cache = os.path.join(base, "final.redscripts")
    with open(cache, "wb") as f:
        f.write(b"\1" * (instances.SMALL_BYTES + 10))
    with open(os.path.join(base, "bin", "ReShade.ini"), "w") as f:
        f.write("OutputDir=%s\n" % instances.win_forms(os.path.join(base, "bin", "exchange"))[1])
    pre = os.path.join(TMP, "prefix")
    os.makedirs(os.path.join(pre, "pfx"))
    open(os.path.join(pre, "pfx", "user.reg"), "w").write("x")
    rec = instances.prepare("fakegame", 2, base, pre, log=lambda *a: None)
    g = rec["game_dir"]
    assert os.stat(os.path.join(g, "data.archive")).st_ino == os.stat(big).st_ino
    assert os.stat(os.path.join(g, "final.redscripts")).st_ino != os.stat(cache).st_ino
    ini = open(os.path.join(g, "bin", "ReShade.ini")).read()
    assert "instances" in ini and "\\fakegame\\2\\game\\bin\\exchange" in ini, ini
    again = instances.prepare("fakegame", 2, base, pre, log=lambda *a: None)
    assert again["game_files"]["copied"] == 0, again
    print("1 ok: instance game folder: archive hard-linked, written cache copied, ini path rewritten; "
          "a second prepare copies nothing")

    # 1b: a Steam client's library in the prefix
    apps = os.path.join(pre, instances.STEAMAPPS)
    os.makedirs(os.path.join(apps, "common"))
    os.symlink(base, os.path.join(apps, "common", "Fake Game"))
    os.symlink("/elsewhere/other", os.path.join(apps, "common", "Other Game"))
    open(os.path.join(apps, "appmanifest_1.acf"), "w").write('"StateFlags"\t\t"4"\n')
    instances.prepare("fakegame", 2, base, pre, log=lambda *a: None)
    iapps = os.path.join(rec["prefix"], instances.STEAMAPPS)
    assert os.readlink(os.path.join(iapps, "common", "Fake Game")) == os.path.realpath(g)
    assert os.readlink(os.path.join(iapps, "common", "Other Game")) == "/elsewhere/other"
    open(os.path.join(iapps, "appmanifest_1.acf"), "w").write('"StateFlags"\t\t"36"\n')   # an offline client's
    st = instances.prepare("fakegame", 2, base, pre, log=lambda *a: None)
    assert '"4"' in open(os.path.join(iapps, "appmanifest_1.acf")).read() and st["prefix_files"]["steam_manifests"] == 1
    print("1b ok: the prefix's Steam library leads to the instance's game folder; app manifests are the installed ones")

    # 2
    with open(config.PATH, "w") as f:
        json.dump({"games": {"fakegame": {"game_dir": base, "prefix": pre, "display": ":101"}}}, f)
    assert config.game("fakegame")["game_dir"] == base
    os.environ["CAPTURE_INSTANCE"] = "2"
    try:
        gi = config.game("fakegame")
        assert gi["game_dir"] == instances.game_dir("fakegame", 2) and gi["prefix"] == instances.prefix_dir("fakegame", 2), gi
        assert "display" not in gi, gi
        assert config.installed_game("fakegame")["game_dir"] == base
    finally:
        os.environ.pop("CAPTURE_INSTANCE", None)
    print("2 ok: config.game() under CAPTURE_INSTANCE=2 gives the instance's folders and no display")

    # 3: a game process found by its environment stays found when the environment becomes unreadable
    import subprocess
    from capture.host import proton
    os.environ["CAPTURE_HOST"] = os.path.join(TMP, "host")
    os.environ["CAPTURE_INSTANCE"] = "3"
    procs = [subprocess.Popen(["bash", "-c", 'exec -a "C:\\\\Games\\\\Fake.exe" sleep 30']) for _ in range(2)]
    real = proton._instance_of
    try:
        time.sleep(0.3)
        first, second = procs[0].pid, procs[1].pid
        readable = {first: 3, second: 4}                                 # the second is another instance's
        proton._instance_of = lambda pid: readable.get(pid, 0)
        assert proton.pids("Fake.exe") == [first], proton.pids("Fake.exe")
        proton._instance_of = lambda pid: -1                             # environments unreadable now
        assert proton.pids("fake.exe") == [first], proton.pids("fake.exe")   # remembered; the other never was ours
        procs[0].kill()
        procs[0].wait()
        assert proton.pids("Fake.exe") == []
        assert json.load(open(proton._known_file(3, "Fake.exe"))) == []  # forgotten once it is gone
    finally:
        proton._instance_of = real
        for p_ in procs:
            p_.kill()
        os.environ.pop("CAPTURE_INSTANCE", None)
    print("3 ok: pids() keeps a game process it found by its environment once the environment is unreadable "
          "(pid and start time); never one it did not find; forgets it when it ends")

    # 4. the environment unreadable and nothing remembered (out/host not writable in a fix job): the exe's own path
    out = os.path.abspath(os.environ["CAPTURE_OUT"])
    z = "Z:" + os.path.join(out, "instances", "cyberpunk", "7", "game", "bin", "x64", "Cyberpunk2077.exe").replace("/", "\\")
    assert proton._instance_of_exe(z) == 7, proton._instance_of_exe(z)
    assert proton._instance_of_exe("Z:\\games\\Cyberpunk 2077\\bin\\x64\\Cyberpunk2077.exe") == -1
    other = "Z:" + os.path.join(out + "_other", "instances", "rdr2", "2", "game", "RDR2.exe").replace("/", "\\")
    assert proton._instance_of_exe(other) == -1, proton._instance_of_exe(other)
    assert proton._instance_of_exe("C:\\windows\\system32\\steam.exe") == -1
    print("4 ok: an exe's Z: path names its instance (7); outside our instances (the installed game's folder, "
          "another checkout's instances) and off Z: it is nobody's (-1), never the installed game's")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("all ok")
