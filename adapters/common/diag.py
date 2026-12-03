"""What a game start that waited in vain was facing: a picture of the whole screen, kept under
out/logs/start_failures/, for the error to name (a launcher prompt, a menu, a dialog nobody answered).
Game-agnostic. RDR2's and GTA V's first starts in the capture pool's Steam slot each ran out their
900 s with the game window up and no loader (2026-12-03); the second starts worked, and nothing
showed what the first ones had stopped at."""
import os
import time

from capture import paths


def save_screen(label):
    """Saves the whole screen as <label>_<time>.png; returns its path, or None."""
    from . import window
    try:
        im = window.grab_screen()
    except Exception:
        im = None
    if im is None:
        return None
    d = os.path.join(paths.OUT, "logs", "start_failures")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "%s_%s.png" % (label, time.strftime("%Y%m%d_%H%M%S")))
    im.save(p)
    return p
