"""A stand-in capture reviewer for tests/test_qc_captures.py: reads the prompt on stdin, writes
spots.json the way a capture reviewer would (nothing for a capture whose location id holds "bad")."""
import json
import os
import sys

prompt = sys.stdin.read()
cid, rd = os.environ["QC_CAPTURE"], os.environ["QC_REVIEW_DIR"]
with open(os.path.join(rd, "seen_prompt.txt"), "w", encoding="utf-8") as f:
    f.write(prompt)
if "bad" in cid:
    sys.exit(1)
spots = [
    {"rank": 2, "categories": ["lighting_continuity"], "confidence": 2, "severity": "minor", "cameras": ["near_temporal_01"],
     "clip_frames": [3], "what": "a faint brightness step", "evidence": "metrics/temporal_flicker.jsonl", "known": None},
    {"rank": 1, "categories": ["npc_continuity"], "confidence": 3, "severity": "moderate", "cameras": ["near_temporal_00"],
     "clip_frames": [2, 3], "what": "a man vanishes mid-street", "evidence": "raw frames", "suspected_cause": "despawn",
     "known": None},
]
with open(os.path.join(rd, "spots.json"), "w", encoding="utf-8") as f:
    json.dump({"capture": cid, "summary": "a street corner; one person vanishes", "suggest": "look", "spots": spots,
               "coverage": "the summary, the previews, two cameras"}, f)
