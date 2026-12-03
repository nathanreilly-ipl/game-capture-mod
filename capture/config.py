"""This machine's settings: out/config.json (gitignored), written by `capture install`.

    {"games": {"rdr2": {"game_dir": "D:\\\\SteamLibrary\\\\steamapps\\\\common\\\\Red Dead Redemption 2"}}}
"""
import os

from . import paths
from .util import read_json, write_json

PATH = os.path.join(paths.OUT, "config.json")


def load():
    return read_json(PATH) if os.path.exists(PATH) else {"games": {}}


def game(name):
    """The game's settings on this machine; under CAPTURE_INSTANCE, the instance's own game folder and
    prefix instead of the installed ones, and no display of its own (the instance's is CAPTURE_DISPLAY):
    capture/host/instances.py."""
    g = load().get("games", {}).get(name, {})
    from .host import instances
    if instances.current():
        g = dict(g, **instances.overrides(name))
        g.pop("display", None)
    return g


def installed_game(name):
    """The game's settings as installed, whatever instance this process is."""
    return load().get("games", {}).get(name, {})


def set_game(name, **values):
    cfg = load()
    cfg.setdefault("games", {}).setdefault(name, {}).update(values)
    write_json(PATH, cfg)


def section(name):
    """A section of this machine's settings other than the games: {"qc": {"max_agents": 2, ...}}."""
    return load().get(name, {})


def set_section(name, **values):
    cfg = load()
    cfg.setdefault(name, {}).update(values)
    write_json(PATH, cfg)
