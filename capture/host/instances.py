"""Several instances of one game on one machine (the capture pool, docs/POOL.md).

Instance k of a game (CAPTURE_INSTANCE=k, k >= 1; 0 or unset is the installed game itself) runs
from its own copies of everything the game writes, and shares what it only reads:

    out/instances/<game>/<k>/game/      the game folder as a hard-link farm of the installed one:
                                        files of SMALL_BYTES and more are hard links (the game's
                                        archives, read only), smaller ones real copies (settings,
                                        our mod and its exchange folder, ini files, scripts), with
                                        the installed folder's absolute paths in them rewritten to
                                        the instance's (ReShade.ini OutputDir, capture_clock.ini).
                                        A large file the game itself writes is a real copy too: a
                                        hard link would let one instance rewrite every other's
                                        (written: its kind is in WRITTEN_EXT, or it changed more
                                        than an hour after most of the game's large files, e.g.
                                        Cyberpunk's r6/cache/final.redscripts.modded and The
                                        Witcher 3's x64.final.redscripts, compiled at each start)
    out/instances/<game>/<k>/proton/    a real copy of the game's Proton prefix (registry, the game
                                        user's folders: saves, settings, The Witcher 3's exchange);
                                        its links into the installed game folder (a Steam client's
                                        library) lead to the instance's game folder instead, and its
                                        Steam app manifests are the installed prefix's
    out/instances/<game>/<k>/instance.json   what it was made from, and when

config.game() hands the instance's game_dir and prefix to everything that asks for them while
CAPTURE_INSTANCE is set, so the adapters need no change: every path they use comes from those two.
The instance's X display is CAPTURE_DISPLAY (the pool gives each slot its own); host.pids() only
sees the processes of this instance (their WINEPREFIX), so two instances on one node never take
each other for their own game; host scratch folders are per instance.

prepare() is idempotent and incremental: it records the installed files it copied (size and
modification time) and copies again only what changed there since (an `install` after the instance
was made), so the instance's own writes (settings the game saved, its logs) are kept otherwise.

Games started through a Steam client (RDR2, GTA V, Kingdom Come, Death Stranding) share one prefix
and one account, and one account runs one game at a time online. Instance 0 (the installed prefix)
is the online one, in the pool's Steam slot. An instance k >= 1 runs its copy's Steam client offline
(proton.steam_offline: no network, the remembered login of the copied loginusers.vdf), so several can
run beside the online one: RDR2 and GTA V do (2026-12-03); a game's launch must work offline for it.
Nothing starts in the installed prefix under an instance not prepared yet (proton._run_prefix).
"""
import glob
import json
import os
import shutil
import time

from .. import paths

SMALL_BYTES = 4 * 1024 * 1024
WRITTEN_EXT = {".log", ".redscripts", ".modded", ".bk", ".bak", ".tmp", ".bmp", ".png", ".jpg", ".sav", ".cache"}
TEXT_EXT = {".ini", ".json", ".txt", ".lua", ".cfg", ".xml", ".toml", ".yaml", ".yml", ".settings", ".reds",
            ".conf", ".log"}


def current():
    """This process's instance number (0: the installed game)."""
    try:
        return max(0, int(os.environ.get("CAPTURE_INSTANCE") or 0))
    except ValueError:
        return 0


def root(game, k=None):
    return os.path.join(paths.OUT, "instances", game, str(current() if k is None else k))


def game_dir(game, k=None):
    return os.path.join(root(game, k), "game")


def prefix_dir(game, k=None):
    return os.path.join(root(game, k), "proton")


def _marker(game, k):
    return os.path.join(root(game, k), "instance.json")


def overrides(game):
    """What config.game() replaces for this process's instance of `game`: {} for instance 0 or an
    instance not prepared yet."""
    k = current()
    if not k or not os.path.exists(_marker(game, k)):
        return {}
    return {"game_dir": game_dir(game, k), "prefix": prefix_dir(game, k)}


def owner(wineprefix):
    """The instance a WINEPREFIX belongs to (0: not an instance's)."""
    real = os.path.realpath(wineprefix)
    base = os.path.realpath(os.path.join(paths.OUT, "instances")) + os.sep
    if not real.startswith(base):
        return 0
    parts = real[len(base):].split(os.sep)   # <game>/<k>/proton/pfx
    try:
        return int(parts[1])
    except (IndexError, ValueError):
        return 0


def win_forms(path):
    """The ways a game's files spell a Linux path: as is, and as Wine's Z: drive."""
    p = os.path.abspath(path)
    z = "Z:" + p.replace("/", "\\")
    return [p, z, z.replace("\\", "\\\\"), "Z:" + p]


def _rewrite(path, pairs):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return False
    new = data
    for old, rep in pairs:
        new = new.replace(old.encode("utf-8"), rep.encode("utf-8"))
    if new != data:
        st = os.stat(path)
        with open(path, "wb") as f:
            f.write(new)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        return True
    return False


def _install_time(src_root):
    """Most of the game's large files' modification time (their median): when it was installed."""
    times = sorted(os.stat(os.path.join(d, f)).st_mtime for d, _, files in os.walk(src_root) for f in files
                   if not os.path.islink(os.path.join(d, f)) and os.path.getsize(os.path.join(d, f)) >= SMALL_BYTES)
    return times[len(times) // 2] if times else 0.0


def _written(name, st, installed):
    return os.path.splitext(name)[1].lower() in WRITTEN_EXT or st.st_mtime > installed + 3600


def _relink(target, where, link_map):
    """A symlink's target, re-pointed from the installed game folder into the instance's (link_map:
    [(installed real path, instance real path)]); other targets as they are."""
    if not link_map:
        return target
    real = os.path.realpath(target if os.path.isabs(target) else os.path.join(where, target))
    for a, b in link_map:
        if real == a or real.startswith(a + os.sep):
            return b + real[len(a):]
    return target


def _sync(src_root, dst_root, manifest, link_big, rewrite_pairs, log, link_map=None):
    """Copies (or hard-links) what changed under src_root since the manifest; returns counts."""
    counts = {"linked": 0, "copied": 0, "rewritten": 0, "kept": 0}
    seen = {}
    installed = _install_time(src_root) if link_big else 0.0
    for d, dirs, files in os.walk(src_root):
        rel_d = os.path.relpath(d, src_root)
        out_d = os.path.normpath(os.path.join(dst_root, rel_d))
        os.makedirs(out_d, exist_ok=True)
        for name in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
            src = os.path.join(d, name)
            rel = os.path.normpath(os.path.join(rel_d, name))
            dst = os.path.join(out_d, name)
            if os.path.islink(src):
                target = _relink(os.readlink(src), d, link_map)
                if not (os.path.islink(dst) and os.readlink(dst) == target):
                    if os.path.lexists(dst):
                        os.remove(dst)
                    os.symlink(target, dst)
                continue
            st = os.stat(src)
            sig = [st.st_size, st.st_mtime_ns]
            seen[rel] = sig
            if link_big and st.st_size >= SMALL_BYTES and not _written(name, st, installed):
                if os.path.exists(dst) and os.stat(dst).st_ino == st.st_ino:
                    counts["kept"] += 1
                    continue
                if os.path.lexists(dst):
                    os.remove(dst)
                os.link(src, dst)
                counts["linked"] += 1
                continue
            if manifest.get(rel) == sig and os.path.exists(dst) and not (
                    os.stat(dst).st_ino == st.st_ino):   # a real copy made earlier, its source unchanged
                counts["kept"] += 1
                continue
            tmp = dst + ".instance_tmp"
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            counts["copied"] += 1
            if rewrite_pairs and os.path.splitext(name)[1].lower() in TEXT_EXT and _rewrite(dst, rewrite_pairs):
                counts["rewritten"] += 1
    return seen, counts


STEAMAPPS = os.path.join("pfx", "drive_c", "Program Files (x86)", "Steam", "steamapps")


def _steam_manifests(base_prefix, pdir):
    """The installed prefix's Steam app manifests, copied again whenever the instance's differ: an offline
    client that once missed the game's folder marks it as needing an update (StateFlags 36) and then
    refuses to start it ("Downloads disabled"; the QC fixers' sandbox, 2026-12-04). The installed
    one, kept by the online client, says what the instance's hard-linked game is."""
    n = 0
    for src in sorted(glob.glob(os.path.join(base_prefix, STEAMAPPS, "appmanifest_*.acf"))):
        dst = os.path.join(pdir, STEAMAPPS, os.path.basename(src))
        with open(src, "rb") as f:
            data = f.read()
        if os.path.exists(dst):
            with open(dst, "rb") as f:
                if f.read() == data:
                    continue
        shutil.copy2(src, dst)
        n += 1
    return n


def prepare(game, k, base_game_dir, base_prefix, log=print):
    """Makes (or brings up to date) instance k of `game` from the installed game folder and prefix.
    Returns the instance's marker record."""
    if k < 1:
        raise ValueError("instance numbers start at 1 (0 is the installed game)")
    base_game_dir, base_prefix = os.path.abspath(base_game_dir), os.path.abspath(base_prefix)
    for p in (base_game_dir, base_prefix):
        if not os.path.isdir(p):
            raise FileNotFoundError("%s: no such folder (is %s installed here?)" % (p, game))
    r = root(game, k)
    os.makedirs(r, exist_ok=True)
    if os.stat(r).st_dev != os.stat(base_game_dir).st_dev:
        raise RuntimeError("%s and %s are on different file systems: an instance's game folder is hard links"
                           % (r, base_game_dir))
    lock = os.path.join(r, ".preparing")
    t0 = time.time()
    while True:
        try:
            os.mkdir(lock)
            break
        except FileExistsError:
            if time.time() - os.path.getmtime(lock) > 3600:
                os.rmdir(lock)
                continue
            if time.time() - t0 > 1800:
                raise RuntimeError("instance %s/%d is being prepared by another process (%s)" % (game, k, lock))
            time.sleep(2)
    try:
        mpath = os.path.join(r, "manifest.json")
        manifest = json.load(open(mpath, encoding="utf-8")) if os.path.exists(mpath) else {}
        gdir, pdir = game_dir(game, k), prefix_dir(game, k)
        pairs = [(a, b) for a, b in zip(win_forms(base_game_dir), win_forms(gdir))]
        pairs += [(a, b) for a, b in zip(win_forms(base_prefix), win_forms(pdir))]
        seen_g, cg = _sync(base_game_dir, gdir, manifest.get("game", {}), True, pairs, log)
        # the prefix's links into the installed game (a Steam client's library: steamapps/common/<game>)
        # lead to the instance's game folder: a client in the instance starts the instance's game
        seen_p, cp = _sync(base_prefix, pdir, manifest.get("prefix", {}), False, None, log,
                           link_map=[(os.path.realpath(base_game_dir), os.path.realpath(gdir))])
        cp["steam_manifests"] = _steam_manifests(base_prefix, pdir)
        with open(mpath + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"game": seen_g, "prefix": seen_p}, f)
        os.replace(mpath + ".tmp", mpath)
        rec = {"game": game, "instance": k, "base_game_dir": base_game_dir, "base_prefix": base_prefix,
               "game_dir": gdir, "prefix": pdir, "prepared": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "game_files": cg, "prefix_files": cp}
        with open(_marker(game, k) + ".tmp", "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=1)
        os.replace(_marker(game, k) + ".tmp", _marker(game, k))
        log("instance %s/%d ready in %.0f s: game %s, prefix %s" % (game, k, time.time() - t0, cg, cp))
        return rec
    finally:
        try:
            os.rmdir(lock)
        except OSError:
            pass
