"""GTA V's eye adaptation held for a take (adapter setting `eye_lock`).

The eye does not stand still in a held world: while a clip frame's many views are shot it creeps towards what
they meter, and the next time step pulls it back, so a take's fixed cameras darkened from clip frame 1 to
0.94-0.81 of it and jumped back after every long sweep (the pool's Vespucci Beach park and Vinewood takes,
2026-12-05; docs/VISUAL_CHECKS.md B1). Its speed comes from three visual settings, `Adaptation.min.step.size`,
`Adaptation.max.step.size` and `Adaptation.step.size.mult` (NaturalVision Enhanced: 0.01, 85, 0.86), which the
game keeps in a table of (name hash, value) pairs and copies into two blocks of its exe's data where they sit
side by side (min, max, mult; Enhanced 1.0.1158.13 under Proton, 2026-12-06). With all three 0 in the table and
in both blocks, a take-like run (63 fixed cameras a clip frame, a step between) kept every frame at 0.9999-1.0000
of the first over five clip frames, where the same run before the write fell to 0.986 in three
(probes/adaptation_probe.py).

The places are found by the names' hashes (joaat) in writable memory and by the three values in a row in the exe's
writable pages, once per game process; the values are put back when the hold ends. A name's hash can also turn up
as the low half of pointers (the pool's instance 1, 2026-12-07: 190 more hits of `Adaptation.max.step.size`, and
the take started unlocked), so the one hit per name lying closest together is taken (within 1 MB; the table's are a
few KB apart); a wrong pick would read values that are nowhere in a row in the exe's data, which refuses too.
"""
import struct

import numpy as np

from ..common import mem

NAMES = ("Adaptation.min.step.size", "Adaptation.max.step.size", "Adaptation.step.size.mult")
CHUNK = 64 << 20


def joaat(s):
    h = 0
    for c in s.lower().encode():
        h = (h + c) & 0xFFFFFFFF
        h = (h + (h << 10)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF
    h ^= h >> 11
    return (h + (h << 15)) & 0xFFFFFFFF


TABLE_SPAN = 1 << 20


def nearest_triple(table):
    """The three entries' value addresses, one per name, taken together where they lie closest: the table holds them
    a few KB apart (min, max, mult sorted by hash: 0x1223fe90, 0x1223e4f8, 0x1223ee10 in a game of 2026-12-07),
    while a name's hash can also turn up elsewhere as the low half of pointers (that game: 190 more of
    `Adaptation.max.step.size`'s, each followed by 0x797e, the pointers' high half)."""
    anchor = min(table, key=lambda k: len(table[k]))
    best = None
    for a0 in table[anchor]:
        pick = [min(table[k], key=lambda a: abs(a - a0)) for k in range(3)]
        span = max(pick) - min(pick)
        if best is None or span < best[0]:
            best = (span, pick)
    if best[0] > TABLE_SPAN:
        raise RuntimeError("the adaptation settings are %d bytes apart at best, not one table (found %s)"
                           % (best[0], {NAMES[k]: len(v) for k, v in table.items()}))
    return best[1]


class EyeLock:
    def __init__(self, exe):
        self.exe = exe
        self.proc = None
        self.places = None       # [(address, original bytes)]
        self.values = None       # (min, max, mult) as the game had them
        self.held = False

    def find(self):
        """The table's three entries and every block holding the three values in a row in the exe's data."""
        if self.places is not None:
            return self.places
        self.proc = self.proc or mem.Process(mem.find_pid(self.exe), write=True)
        hashes = {joaat(n): i for i, n in enumerate(NAMES)}
        want = np.array(sorted(hashes), dtype=np.uint32)
        table = {}
        for rb, rs, prot, kind in self.proc.regions(writable_only=True):
            for off in range(0, rs, CHUNK):
                raw = self.proc.read(rb + off, min(CHUNK, rs - off))
                if not raw:
                    break
                a = np.frombuffer(raw[: len(raw) - len(raw) % 4], dtype=np.uint32)
                for i in np.flatnonzero(np.isin(a, want)):
                    table.setdefault(hashes[int(a[i])], []).append(rb + off + 4 * int(i) + 4)
        if sorted(table) != [0, 1, 2]:
            raise RuntimeError("expected each adaptation setting in the visual settings, found %s"
                               % {NAMES[k]: len(v) for k, v in table.items()})
        addrs = nearest_triple(table)
        self.values = tuple(struct.unpack("<f", self.proc.read(a, 4))[0] for a in addrs)
        pattern = struct.pack("<3f", *self.values)
        base, size = self.proc.module(self.exe)
        blocks = []
        for rb, rs, prot, _ in self.proc.regions(writable_only=True):
            if rb + rs <= base or rb >= base + size:
                continue
            raw = self.proc.read(rb, rs) or b""
            at = raw.find(pattern)
            while at >= 0:
                if at % 4 == 0:
                    blocks.append(rb + at)
                at = raw.find(pattern, at + 4)
        if not blocks:
            raise RuntimeError("the adaptation settings %s are nowhere in a row in %s's data" % (self.values, self.exe))
        places = addrs + [b + 4 * k for b in blocks for k in range(3)]
        self.places = [(a, self.proc.read(a, 4)) for a in places]
        return self.places

    def hold(self):
        """Every place 0: the eye stays where it is."""
        for a, _ in self.find():
            self.proc.write(a, struct.pack("<f", 0.0))
        self.held = True
        return {"held": True, "places": len(self.places), "values": [round(v, 4) for v in self.values]}

    def release(self):
        if self.held and self.places:
            for a, orig in self.places:
                try:
                    self.proc.write(a, orig)
                except OSError:
                    pass   # the game is gone
        self.held = False

    def close(self):
        self.release()
        if self.proc is not None:
            self.proc.close()
        self.proc, self.places, self.values = None, None, None
