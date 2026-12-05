"""The per-shot picture check (capture/checks.py) without the game.

    uv run --project . python tests/test_checks.py

1. A sweep turning step by step towards grey walls passes (GTA V, Vinewood corner, 2026-12-05: 19.4,
   18.0, 16.9, 15.9 against a median of 46.1 failed the take); a pause screen after it does not.
2. A clip camera's sudden drop to a grey or black picture is caught, against its own frames.
3. A camera grey all take long (The Witcher 3's docks: 11 against 42) passes.
"""
import os
import sys
import tempfile

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from capture.checks import PictureCheck  # noqa: E402

TMP = tempfile.mkdtemp()


def picture(sat, lum=110.0):
    """A 400x225 picture of the given mean saturation (max - min channel) and about that luminance."""
    a = np.full((225, 400, 3), lum, np.float32)
    a[..., 0] += sat * 2 / 3
    a[..., 2] -= sat / 3
    p = os.path.join(TMP, "%.2f_%.2f.png" % (sat, lum))
    Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(p)
    return p


def main():
    c = PictureCheck()
    for k in range(40):
        assert not c.check(picture(48.0 if k % 2 else 44.0), "near_sweep_insideout")[0]
        assert not c.check(picture(46.0), "near_temporal_00")[0]
    sat = 46.0
    for k in range(25):                          # turning towards grey walls, 6% less colour a pose
        sat *= 0.94
        problems, st = c.check(picture(sat), "near_sweep_insideout")
        assert not problems, (k, sat, problems)
    assert sat < 0.35 * 46.0, sat                # well under the old limit against the median
    problems, _ = c.check(picture(5.0, 60.0), "near_sweep_insideout")
    assert problems and "grey" in problems[0], problems   # a pause screen right after: still caught
    print("1 ok: a sweep fading to saturation %.1f passes step by step; a pause screen (5) after it is caught" % sat)

    problems, _ = c.check(picture(12.0), "near_temporal_00")
    assert problems and "grey" in problems[0], problems
    problems, _ = c.check(picture(46.0, 8.0), "near_temporal_00")
    assert problems and any("dark" in p for p in problems), problems
    print("2 ok: a clip camera's sudden drop to grey (12 against 46) or black (luminance 8) is caught")

    c = PictureCheck()
    for k in range(40):
        assert not c.check(picture(42.0), "near_temporal_%02d" % (k % 4))[0]
    for k in range(10):
        assert not c.check(picture(11.0), "near_temporal_09")[0], k
    print("3 ok: a camera at saturation 11 all take long passes beside others at 42")


if __name__ == "__main__":
    main()
