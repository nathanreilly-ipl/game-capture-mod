"""No-game tests of capture/deliver.py: a camrig/v1 multirig rig becomes a production-shaped multirig plan.

    uv run --project . python tests/test_deliver.py
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from capture import deliver  # noqa: E402


def cam(name, kind, time, meta, poses=1):
    c2w = np.eye(4)
    c2w[:3, 3] = [1.0, 2.0, 3.0]
    return {"name": name, "group": name.rsplit("_", 1)[0], "kind": kind, "w": 2560, "h": 1440, "fx": 1396.0,
            "fy": 1396.0, "cx": 1280.0, "cy": 720.0, "vfov_deg": 54.5, "time": time, "c2w": [c2w.tolist()] * poses,
            "meta": meta}


def main():
    play = {"mode": "play", "first": 1, "last": 120}
    rig = {"rig": "multirig", "seed": 1234, "fps": 30.0, "clip_frames": 120, "cameras": [
        cam("H_near_temporal_00", "temporal", play, {"ring_slot": 0, "sampling": "uniform",
                                                     "production_label": "SYN_StdmHNearTemporalCam_00"}),
        cam("H_near_moving", "moving", play, {"pattern": "jitter", "production_label": "SYN_StdmHNearMovingCam_00"}, 120),
        cam("H_near_freecam_01", "freecam", play, {"free_view": {"view": 1}, "production_label": "SYN_StdmHNearFreeCam_01"}),
        cam("H_near_spacetime", "spacetime", {"mode": "play", "first": 1, "last": 56},
            {"spacetime": {"frames": 56}, "production_label": "SYN_StdmHNearSpaceTimeCam_056"}, 56),
        cam("H_near_sweep_t051", "sweep", {"mode": "frozen", "frame": 52},
            {"variant": "v345t51", "spatial_moment": "t51", "spatial_t": 51,
             "production_label": "SYN_StdmHNearSpatialT51Cam_345"}, 345),
        cam("H_near_sweep_elev", "sweep", {"mode": "frozen", "frame": 1},
            {"variant": "cw345elev", "elevation": {"elev_deg": 39.0}, "production_label": "SYN_StdmHNearSpatialElevCam_345"}, 345),
        cam("H_far_temporal_00", "temporal", play, {"ring_slot": 0, "production_label": "SYN_StdmHFarTemporalCam_00"}),
    ], "record": {"subject": {"height_m": 2.0, "radius_m": 0.5}, "center_cv": [0.0, -1.0, 0.0],
                  "stdm": {"window": [1, 120], "vfov_deg": 54.5, "temporal_slots": {"uniform": [0, 5], "random": [6, 9]}}}}
    captured = {c["meta"]["production_label"] for c in rig["cameras"]} - {"SYN_StdmHFarTemporalCam_00"}
    p = deliver.plan(rig, "gc00000001", captured)
    by = {c["label"]: c for c in p["cameras"]}
    assert set(by) == captured, sorted(by)                        # only what the take captured
    assert {c["group"] for c in p["cameras"]} == {"stdm_H_near"}, p["cameras"]
    assert by["SYN_StdmHNearTemporalCam_00"]["kind"] == "temporal"
    assert by["SYN_StdmHNearTemporalCam_00"]["time"] == {"play": [1, 120], "spatial_ring_index": 0, "sampling": "uniform"}
    assert by["SYN_StdmHNearSpaceTimeCam_056"]["kind"] == "st56" and len(by["SYN_StdmHNearSpaceTimeCam_056"]["c2w"]) == 56
    t51 = by["SYN_StdmHNearSpatialT51Cam_345"]
    assert t51["kind"] == "v345t51" and t51["time"]["freeze"] == 52 and t51["time"]["spatial_t"] == 51, t51["time"]
    assert by["SYN_StdmHNearSpatialElevCam_345"]["kind"] == "cw345elev"
    assert by["SYN_StdmHNearSpatialElevCam_345"]["time"]["elevation"] == {"elev_deg": 39.0}
    # the rig frame (+Y up) to multirig's CV world (Y down): y and z of the position negated, the camera axes too
    c2w = np.asarray(by["SYN_StdmHNearTemporalCam_00"]["c2w"][0])
    assert np.allclose(c2w[:3, 3], [1.0, -2.0, -3.0]) and np.allclose(c2w[:3, :3], np.diag([1.0, -1.0, -1.0])), c2w
    assert p["subjects"][0]["bbox_hi_ue_cm"] == [50.0, 50.0, 200.0] and p["floor_z_ue_cm"] == 0.0
    assert p["stdm"]["temporal_slots"]["random"] == []              # no random temporal views captured
    assert p["frame"]["up"] == [0.0, -1.0, 0.0] and p["render_state"]["dgs_depth"] is False
    assert p["jobs"] == [{"group": "stdm_H_near", "resolution": [2560, 1440]}]
    h = deliver.hash_of("rdr2-saint-denis-corner-street-001-multirig-d3cdfa5e-9f6565ed")
    assert h.startswith("gc") and len(h) == 10 and h[2:].isdigit() and h == deliver.hash_of(
        "rdr2-saint-denis-corner-street-001-multirig-d3cdfa5e-9f6565ed")
    try:
        deliver.plan(rig, "gc1", {"SYN_StdmHNearMovingCam_00"})
        raise AssertionError("a take without temporal view 00 must be refused")
    except SystemExit:
        pass
    # which captures go to the page, and their QC tag (Nathan, 2026-12-05: every finished capture, rejects tagged)
    import tempfile
    take = tempfile.mkdtemp()
    rv = {"state": "reviewed", "suggest": "look", "spots": [{}, {}], "summary": "s", "finished_at": "t"}
    assert deliver.wanted({"take_dir": take, "review": rv})
    assert deliver.wanted({"take_dir": take, "review": {"state": "queued"}})                   # before its review
    assert deliver.wanted({"take_dir": take, "review": dict(rv, suggest="drop")})              # a suggested drop
    assert deliver.wanted({"take_dir": take, "review": rv, "decision": {"action": "drop"}})    # his drop: tagged
    assert not deliver.wanted({"take_dir": os.path.join(take, "gone"), "review": rv})          # no take, nothing
    t = deliver.qc_tag("rdr2", "c1", {"review": rv, "location": {"id": "loc"}})
    assert t["status"] == "pending" and t["verdict"] is None and t["review"]["suggest"] == "look" and t["review"]["spots"] == 2
    t = deliver.qc_tag("rdr2", "c1", {"review": rv, "decision": {"action": "retake", "reason": "r", "at": "x"}})
    assert t["status"] == "retake" and t["reason"] == "r" and t["decided_at"] == "x"
    # the publisher's queue (no mail sent here): the set a row belongs in, against the set the publisher last heard of
    deliver.ROOT = tempfile.mkdtemp()
    tag = deliver.qc_tag("rdr2", "c1", {"review": rv, "location": {"id": "loc"}})
    A, P = deliver.SETS["accepted"], deliver.SETS["pending"]
    deliver.queue("gc1", "c1", tag)                                        # new, no verdict: the pending set
    deliver.queue("gc2", "c2", dict(tag, status="accepted"))               # accepted, was pending: a move
    deliver.queue("gc3", "c3", dict(tag, status="dropped"))                # dropped after it was published: moved
    deliver.queue("gc4", "c4", dict(tag, status="retake"))                 # retaken before anyone heard of it: new
    q = deliver._load_queue()
    q["published"] = {"gc2": P, "gc3": A}
    m = deliver.plan_mail(q)
    R, T = deliver.SETS["dropped"], deliver.SETS["retake"]
    assert [h for h, _ in m["publish"][P]] == ["gc1"] and [h for h, _ in m["publish"][T]] == ["gc4"], m
    assert sorted((h, was, it["set"]) for h, it, was in m["move"]) == [("gc2", P, A), ("gc3", A, R)], m
    assert m["withdraw"] == [] and all(s_ in deliver.LABELS for s_ in deliver.SETS.values()), m
    print("3 ok: the publisher's list: new rows into the pending set, a verdict moves a row to its set (accepted, "
          "retake, rejected); nothing is withdrawn")
    print("2 ok: every capture with its take goes to the page, reviewed or not, a suggested or decided drop too; the "
          "QC tag is pending until his verdict")
    print("1 ok: a multirig rig becomes multirig's plan (groups, kinds, times, CV-world poses, subject box, "
          "jobs; only captured cameras; random temporal slots dropped); the hash is stable gc + 8 digits")


if __name__ == "__main__":
    main()
