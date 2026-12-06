"""The QC tools on made-up data (no game): tools/npc_tracks.py, tools/temporal_flicker.py and
tools/camera_brightness.py flag what they should and nothing else.

    uv run --project . python tests/test_qc_tools.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import camera_brightness  # noqa: E402
import npc_tracks  # noqa: E402
import temporal_flicker  # noqa: E402


def thing(i, kind, x, y, z=0.0):
    return {"id": i, "kind": kind, "owned": False, "center": [x, y, z], "axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            "half": [0.3, 0.3, 0.9]}


def main():
    tmp = tempfile.mkdtemp()
    take = os.path.join(tmp, "take")
    os.makedirs(take)
    rows = []
    for f in range(1, 31):
        things = [thing(1, "human", 0.05 * f, 0.0)]                         # walks 1.5 m/s, steady
        things.append(thing(2, "human", 5.0 + (3.0 if f >= 15 else 0.0), 5.0))   # jumps 3 m in one step
        if f < 20:
            things.append(thing(3, "human", -5.0, 0.0))                      # vanishes at 20
        x4 = 10.0 + 0.05 * min(f, 10)                                        # walks, then stops dead at the player
        things.append(thing(4, "human", x4, 0.0))
        things.append(thing(5, "vehicle", -10.0, 10.0, 0.0 if f < 25 else 1.2))   # a cart lifting off
        if f >= 10:
            things.append(thing(6, "human", 0.0, -7.6 + 0.05 * (f - 10)))  # walks in at the reach's edge (7.85 m)
        things.append(thing(7, "human", -3.0, -3.0))                     # two standing inside each other
        things.append(thing(8, "human", -3.1, -3.0))
        things.append(thing(9, "human", 10.4, 3.5 - 0.05 * f, 30.0))     # on a walkway 30 m above the player's spot
        things.append(thing(10, "human", 20.0, 20.0))                    # two standing shoulder to shoulder,
        things.append(thing(11, "human", 20.55, 20.0))                   # boxes 0.05 m into each other
        things.append(thing(12, "vehicle", 30.0 + 0.1 * f, -20.0, 0.025 * f))   # a cart driving up a street (grade 0.25)
        rows.append({"frame": f, "instant": 100 + f / 30.0, "things": things})
    with open(os.path.join(take, "npc_tracks.jsonl"), "w") as fh:
        fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
    json.dump({"subject_position": [10.6, 0.5, 0.0]}, open(os.path.join(take, "take.json"), "w"))
    # a camera at (0.6, -1.5) looking +y at the walker id 1 (at about 0.6, 0 around clip frame 12), and one
    # looking away
    json.dump({"placement": {"rig_center_world": [0.0, 0.0, 0.0]}, "steps": [{"frame": f, "shots": [
        {"name": "t%03d_near_temporal_00_000" % f, "pos": [0.6, -1.5, 0.9], "fwd": [0.0, 1.0, 0.0], "vfov_deg": 60},
        {"name": "t%03d_near_temporal_16_000" % f, "pos": [0.6, -1.5, 0.9], "fwd": [0.0, -1.0, 0.0], "vfov_deg": 60}]}
        for f in range(1, 31)]}, open(os.path.join(take, "shots.json"), "w"))
    rep = npc_tracks.analyse(take)
    assert rep["tracks"] == 12, rep["tracks"]      # linked by position (ids are not trusted): one track each
    starts = {1: (0.05, 0.0), 2: (5.0, 5.0), 3: (-5.0, 0.0), 4: (10.05, 0.0), 5: (-10.0, 10.0), 6: (0.0, -7.6),
              7: (-3.0, -3.0), 8: (-3.1, -3.0), 9: (10.4, 3.45), 10: (20.0, 20.0), 11: (20.55, 20.0), 12: (30.1, -20.0)}
    by, seen = {}, {}
    for tr in rep["by_track"]:
        x, y = tr["path"][0]
        who = min(starts, key=lambda k: (starts[k][0] - x) ** 2 + (starts[k][1] - y) ** 2)
        by[who] = {f["flag"] for f in tr["flags"]}
        seen.update({(who, f["flag"]): f.get("seen_by") for f in tr["flags"]})
    assert seen[(4, "stop")] == [], seen            # stops out of both cameras' views (10 m to the side)
    assert seen[(5, "lift")] == ["near_temporal_00"], seen   # the cart is in front of camera 00, behind 16
    assert by[1] == set(), by
    assert "teleport" in by[2], by
    assert "pop" in by[3], by
    assert {"stop", "player"} <= by[4], by
    assert "player" not in by[9], by              # passing right over the player's spot, 30 m up
    assert "lift" in by[5], by
    assert by[12] == set(), by                    # climbing along the ground is not a lift ...
    climb = [tr for tr in rep["by_track"] if tr["path"][0][0] > 29][0]["climb"]
    assert abs(climb["grade"] - 0.25) < 0.01 and climb["rise_m"] == 0.72, climb   # ... but kept on the track
    assert by[7] == {"overlap"} and by[8] == {"overlap"}, by
    assert len(rep["overlaps"]) == 30, len(rep["overlaps"])     # the one pair, every clip frame
    assert by[10] == set() and by[11] == set(), by   # touching is not flagged ...
    cont = {tuple(c["tracks"]): c for c in rep["contacts"]}
    assert len(cont) == 2, rep["contacts"]        # ... but listed in contacts, beside the overlapping pair
    deep = rep["contacts"][0]
    assert len(deep["frames"]) == 30 and abs(deep["deepest_m"] - 0.5) < 1e-6 and deep["closest_m"] == 0.1, deep
    light = rep["contacts"][1]
    assert len(light["frames"]) == 30 and abs(light["deepest_m"] - 0.05) < 1e-3, light
    assert by[6] == set(), by                     # entering at the edge is not a pop ...
    ev = {(e["frame"], e["what"], e["at"]) for e in rep["events"]}
    assert (10, "enters", "edge") in ev and (20, "vanishes", "inside") in ev, rep["events"]   # ... but an event
    close = rep["close_to_camera"]
    assert close and all(c["camera"] == "near_temporal_00" and c["id"] == 1 for c in close), close   # id: the list position
    assert 12 in {c["clip_frame"] for c in close}, close
    npc_tracks.draw(rep, os.path.join(tmp, "map.png"))
    assert os.path.getsize(os.path.join(tmp, "map.png")) > 1000
    print("1 ok: npc_tracks flags a teleport, a vanishing person, a dead stop at the hidden player, a lift; "
          "a cart driving up a street not a lift; a steady walker unflagged; the walker close in front of one camera, not the one looking away; one walking in at "
          "the reach's edge listed, not flagged; two people inside each other flagged, two touching listed in contacts; each flag with the cameras that show it (%s)" % rep["flag_counts"])


def flicker():
    """temporal_flicker's brightness steps: a camera panning over a steady scene has none (no pixel stays
    alike through its clip, so each step is measured over the pixels its two frames share); a fixed camera
    whose whole frame steps 3 levels at clip frame 6 is flagged there."""
    import numpy as np
    from PIL import Image
    rng = np.random.default_rng(7)
    scene = np.kron(rng.integers(30, 210, (30, 60)), np.ones((32, 32))).astype(np.float32)   # 960x1920, 32-px blocks
    tmp = tempfile.mkdtemp()

    def shots(name, frames):
        out = []
        for i, f in enumerate(frames, 1):
            path = os.path.join(tmp, "%s_%02d.png" % (name, i))
            Image.fromarray(np.repeat(np.clip(f, 0, 255).astype(np.uint8)[..., None], 3, axis=2)).save(path)
            out.append((i, path))
        return out

    pan = temporal_flicker.measure(shots("pan", [scene[:540, 4 * i: 4 * i + 960] for i in range(40)]))[0]
    assert pan["level_pixels"] < 0.02, pan["level_pixels"]                  # the pairwise path (4 px a clip frame, 160 in all)
    assert not pan["brightness_step_flags"] and not pan["brightness_blips"], pan
    assert max(abs(v) for v in pan["brightness_steps"]) < 0.3, pan["brightness_steps"]
    fixed = temporal_flicker.measure(shots("fix", [scene[:540, :960] + (3.0 if i >= 5 else 0.0) for i in range(14)]))[0]
    assert [f["to_clip_frame"] for f in fixed["brightness_step_flags"]] == [6], fixed["brightness_step_flags"]
    print("2 ok: temporal_flicker: a panning camera over a steady scene has no brightness step or blip (largest %.3f "
          "levels); a fixed camera's 3-level step is flagged at its clip frame" % max(abs(v) for v in pan["brightness_steps"]))


def brightness():
    """camera_brightness: 20 fixed cameras over 12 clip frames at 100 levels; cameras 0-7 dip 4% at clip frames 6-7
    (an eye re-adapting in some cameras only: the median over cameras stays at 1.0), camera 9 blips +3 levels at 10;
    a moving camera that changes brightness with its view is left out."""
    tmp = tempfile.mkdtemp()
    rows = []
    for f in range(1, 13):
        for c in range(20):
            v = 100.0 * (0.96 if c < 8 and f in (6, 7) else 1.0) + (3.0 if c == 9 and f == 10 else 0.0)
            rows.append({"name": "t%03d_near_temporal_%02d_000" % (f, c), "frame": f, "accepted": True,
                         "file": "raw/x.bmp", "picture": {"luminance": v},
                         "rendered_pos": "%d 0 2" % c, "rendered_rot": "-10 0 %d" % (10 * c)})
        rows.append({"name": "t%03d_near_moving_000" % f, "frame": f, "accepted": True, "file": "raw/x.bmp",
                     "picture": {"luminance": 80.0 + 5 * f}, "rendered_pos": "%.2f 0 2" % (0.1 * f),
                     "rendered_rot": "-10 0 0"})
    with open(os.path.join(tmp, "capture_log.jsonl"), "w") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in rows))
    r = camera_brightness.measure(tmp)
    assert r["cameras"] == 20, r["cameras"]                                  # the moving camera left out
    assert abs(r["off_share"] - 17 / 240) < 1e-4, r["off_share"]             # 16 dipped shots and the blip (3%)
    assert {x["frame"] for x in r["frames_most_off"][:2]} == {6, 7}, r["frames_most_off"]
    assert abs(r["worst"]["ratio"] + 0.04) < 1e-6, r["worst"]
    assert r["by_frame"][6] == 1.0, r["by_frame"]                           # the median over cameras hides it
    assert [(b["frame"], b["camera"]) for b in r["blips"]] == [(10, "near_temporal_09")], r["blips"]
    print("3 ok: camera_brightness: 8 of 20 fixed cameras 4%% darker at two clip frames found (off_share %.3f) where "
          "the median over cameras reads 1.0; a 3-level one-shot blip found; a moving camera left out" % r["off_share"])


if __name__ == "__main__":
    main()
    flicker()
    brightness()
