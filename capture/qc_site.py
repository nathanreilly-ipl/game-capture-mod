"""The QC site (docs/QC_LOOP.md, "The QC site"): one page for every game's QC rounds, served from the
files under out/qc as they are, so a round appears when tools/qc_round.py writes it and its findings
when `capture qc report` does; nothing is deployed. Nathan reviews there: agree, disagree or can't
tell on each agent finding, a comment, done to close it, and findings of his own; a submission goes
to out/qc_site/human/<game>/round-NN/ and into the ledger at once (capture.qc.human_import), and an
event tells the master session.

    capture qc site [--port 8765] [--host 0.0.0.0]     (process-host run qc-site)
    capture qc site --url                               where it runs and how to forward it

Access: a token (~/.config/qc-site/token, made on the first start, readable by the owner only),
given once as ?token=... and kept as a cookie; the port is reachable from the cluster's network.
Python's standard library only.
"""
import datetime
import glob
import http.server
import json
import mimetypes
import os
import re
import secrets
import signal
import socket
import sys
import threading
import urllib.parse

from . import qc
from .util import read_json, write_json

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qc_site_static")
TOKEN_FILE = os.path.join(os.path.expanduser("~"), ".config", "qc-site", "token")
ADDRESS = os.path.join(qc.SITE, "address.json")
TITLES = {"rdr2": "Red Dead Redemption 2", "gtave": "GTA V Enhanced", "gtav": "GTA V Legacy", "cyberpunk": "Cyberpunk 2077",
          "witcher3": "The Witcher 3", "kcd": "Kingdom Come: Deliverance", "deathstranding": "Death Stranding DC"}
ROUND_RE = re.compile(r"round-(\d+)")
IMAGES = (".jpg", ".jpeg", ".png", ".gif", ".webp")


def token():
    if not os.path.exists(TOKEN_FILE):
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(24) + "\n")
    return open(TOKEN_FILE).read().strip()


# --- data -----------------------------------------------------------------------------------------
def _mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0.0


def _iso(t):
    return datetime.datetime.fromtimestamp(t).isoformat(timespec="seconds") if t else None


def games():
    if not os.path.isdir(qc.ROOT):
        return []
    return sorted(g for g in os.listdir(qc.ROOT) if not g.startswith(".") and os.path.isdir(os.path.join(qc.ROOT, g))
                  and (glob.glob(os.path.join(qc.ROOT, g, "round-*")) or os.path.exists(qc.ledger_path(g))))


def rounds(game):
    out = []
    for d in glob.glob(os.path.join(qc.ROOT, game, "round-*")):
        m = ROUND_RE.fullmatch(os.path.basename(d))
        if m and os.path.exists(os.path.join(d, "manifest.json")):
            out.append(int(m.group(1)))
    return sorted(out)


def _round_state(game, rnd, st):
    if int(st.get("round") or 0) == rnd and st.get("state"):
        return st["state"]
    return "reviewed" if os.path.exists(os.path.join(qc.feedback_dir(game, rnd), "findings.json")) else "not reviewed"


def index():
    """Every game, its rounds and their state, for the site's tabs and round lists."""
    state = qc.load_state().get("games", {})
    out = []
    for g in games():
        st = state.get(g, {})
        led = qc.load_ledger(g)["findings"]
        rs = []
        for r in rounds(g):
            rd = qc.round_dir(g, r)
            man = read_json(os.path.join(rd, "manifest.json"))
            fb = os.path.join(qc.feedback_dir(g, r), "findings.json")
            n = {"3": 0, "2": 0, "1": 0}
            carried = 0
            if os.path.exists(fb):
                data = read_json(fb)
                for f in data.get("findings", []):
                    n[str(f.get("confidence"))] = n.get(str(f.get("confidence")), 0) + 1
                carried = len(data.get("carried", []))
            rs.append({"round": r, "state": _round_state(g, r, st), "commit": man.get("commit"),
                       "takes": len(man.get("takes", [])), "created": _iso(_mtime(os.path.join(rd, "manifest.json"))),
                       "findings": n, "carried": carried,
                       "human": sum(1 for e in led.values() if e.get("source") == "human" and e.get("first_round") == r),
                       "changed": max(_mtime(fb), _mtime(qc.ledger_path(g)), _mtime(os.path.join(rd, "manifest.json")))})
        out.append({"game": g, "title": TITLES.get(g, g), "rounds": rs,
                    "ledger": {k: sum(1 for e in led.values() if qc._status(e) == k) for k in qc.LIVE + qc.CLOSED},
                    # capture QC (a production take pinned to a round, accepted or rejected): BACKLOG
                    "captures": {"built": False}})
    return {"games": out, "now": _iso(datetime.datetime.now().timestamp())}


def _rel(game, rnd, path):
    return "/files/%s/%s/%s" % (urllib.parse.quote(game), qc.round_name(rnd), urllib.parse.quote(path))


def _list(d, exts=None):
    if not os.path.isdir(d):
        return []
    return sorted(n for n in os.listdir(d) if not exts or n.lower().endswith(exts))


def _read_text(p, limit=20000):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return None


def _jsonl(p):
    out = []
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if line.startswith("{"):
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def _camera(name):
    """t012_near_temporal_00_000 -> near_temporal_00"""
    parts = name.split("_", 1)
    return parts[1].rsplit("_", 1)[0] if len(parts) > 1 else name


def take_view(game, rnd, entry):
    """Everything a take of a round holds, laid out for the page; unknown files listed as they are."""
    name = entry["take"]
    d = os.path.join(qc.round_dir(game, rnd), name)
    known_files = {"capture_log.jsonl", "steps.jsonl", "shots.json", "take.json", "npc_tracks.jsonl"}
    known_dirs = {"raw", "videos", "sheets", "metrics", "evidence"}
    v = dict(entry)
    v["frames_text"] = entry.get("frames") if isinstance(entry.get("frames"), str) else None
    v["videos"] = [_rel(game, rnd, "%s/videos/%s" % (name, n)) for n in _list(os.path.join(d, "videos"), (".mp4", ".webm"))]
    v["sheets"] = [_rel(game, rnd, "%s/sheets/%s" % (name, n)) for n in _list(os.path.join(d, "sheets"), IMAGES)]
    v["evidence"] = [{"name": n, "url": _rel(game, rnd, "%s/evidence/%s" % (name, n))}
                     for n in _list(os.path.join(d, "evidence"), IMAGES)]
    v["evidence_text"] = {n: _read_text(os.path.join(d, "evidence", n)) for n in _list(os.path.join(d, "evidence"), (".md",))}
    v["metric_images"] = [{"name": n, "url": _rel(game, rnd, "%s/metrics/%s" % (name, n))}
                          for n in _list(os.path.join(d, "metrics"), IMAGES) if not n.startswith("npc_tracks")]
    tf = _jsonl(os.path.join(d, "metrics", "temporal_flicker.jsonl"))
    v["temporal"] = [{k: m.get(k) for k in ("camera", "clip_frames", "roughness", "share_over_12", "brightness_jitter",
                                            "first_step_ratio", "exposure_drift", "exposure_drift_range", "pop_count",
                                            "brightness_step_flags", "brightness_blips", "worst")} for m in tf]
    sw = _jsonl(os.path.join(d, "metrics", "sweep_flicker.jsonl"))
    sww = _jsonl(os.path.join(d, "metrics", "sweep_flicker_warped.jsonl"))
    v["sweep"] = {"plain": sw[-1] if sw else None, "warped": sww[-1] if sww else None}
    npc = os.path.join(d, "metrics", "npc_tracks.json")
    if os.path.exists(npc):
        n = read_json(npc)
        v["npc"] = {"tracks": n.get("tracks"), "flag_counts": n.get("flag_counts"), "reach_m": n.get("reach_m"),
                    "events": (n.get("events") or [])[:200], "overlaps": len(n.get("overlaps") or []),
                    "close_to_camera": len(n.get("close_to_camera") or []),
                    "by_track": [{k: t.get(k) for k in ("track", "kind", "frames", "path_m", "mean_speed_m_s",
                                                         "closest_to_player_m")} | {"flags": sorted({f["flag"] for f in t.get("flags", [])})}
                                 for t in (n.get("by_track") or [])[:80]],
                    "images": [{"name": x, "url": _rel(game, rnd, "%s/metrics/%s" % (name, x))}
                               for x in _list(os.path.join(d, "metrics"), IMAGES) if x.startswith("npc_tracks")]}
    tj = os.path.join(d, "take.json")
    if os.path.exists(tj):
        t = read_json(tj)
        v["take_json"] = {k: t.get(k) for k in ("status", "started", "finished", "seconds", "commit", "render", "cleared",
                                                 "subject_position", "preroll_steps", "preroll_wait_s", "obstructions")
                          if t.get(k) is not None}
        sset = t.get("settings") or {}
        v["take_json"]["settings"] = {k: sset.get(k) for k in ("cameras", "last_frame", "clock", "qc_round", "adapter")
                                      if sset.get(k) is not None}
    frames = []
    cl = os.path.join(d, "capture_log.jsonl")
    if os.path.exists(cl):
        for r in _jsonl(cl):
            if not r.get("accepted"):
                continue
            stem = os.path.splitext(r.get("file") or "")[0]
            if stem and os.path.exists(os.path.join(d, stem + ".jpg")):
                frames.append({"frame": r.get("frame"), "camera": _camera(r.get("name", "")), "name": r.get("name"),
                               "url": _rel(game, rnd, "%s/%s.jpg" % (name, stem)),
                               "world_time_s": r.get("world_time_s"), "wall_time": r.get("wall_time")})
    v["frames"] = frames
    other = []
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if n in known_files or n in known_dirs:
            continue
        other.append({"name": n, "url": _rel(game, rnd, "%s/%s" % (name, n))})
    for sub in ("metrics", "evidence"):
        for n in _list(os.path.join(d, sub)):
            if not n.lower().endswith(IMAGES + (".md", ".json", ".jsonl")):
                other.append({"name": "%s/%s" % (sub, n), "url": _rel(game, rnd, "%s/%s/%s" % (name, sub, n))})
    v["other"] = other
    return v


def _evidence_url(game, rnd, p):
    """An image path a reviewer gave (absolute, or relative to the repository, on whichever machine) as
    a site URL, when it lies inside one of the game's rounds."""
    s = str(p).replace("\\", "/")
    m = list(re.finditer(r"/%s/round-(\d+)/(.+)$" % re.escape(game), "/" + s))
    if not m:
        return None
    r, rest = int(m[-1].group(1)), m[-1].group(2)
    if os.path.exists(os.path.join(qc.round_dir(game, r), rest)):
        return _rel(game, r, rest)
    return None


def round_view(game, rnd):
    rd = qc.round_dir(game, rnd)
    if not os.path.exists(os.path.join(rd, "manifest.json")):
        return None
    man = read_json(os.path.join(rd, "manifest.json"))
    entries = man.get("takes") or [{"take": t} for t in qc.takes(game, rnd)]
    st = qc.load_state().get("games", {}).get(game, {})
    led = qc.load_ledger(game)["findings"]
    fbd = qc.feedback_dir(game, rnd)
    data = read_json(os.path.join(fbd, "findings.json")) if os.path.exists(os.path.join(fbd, "findings.json")) else None
    known = read_json(os.path.join(fbd, "known_findings.json")).get("findings", []) \
        if os.path.exists(os.path.join(fbd, "known_findings.json")) else []
    ids = set()
    if data:
        for f in data.get("findings", []):
            ids.add(f.get("id"))
            ev = f.get("evidence") or {}
            f["image_urls"] = [u for u in (_evidence_url(game, rnd, i) for i in ev.get("images", [])) if u]
        ids |= {c["id"] for c in data.get("carried", [])} | {g.get("previous_id") for g in data.get("gone", [])}
    ids |= {k["id"] for k in known}
    human = [dict(e, status=qc._status(e)) for e in led.values() if e.get("source") == "human" and e.get("first_round") == rnd]
    ids |= {e["id"] for e in human}
    ledger = {i: dict(led[i], status=qc._status(led[i])) for i in ids if i in led}
    return {"game": game, "title": TITLES.get(game, game), "round": rnd, "state": _round_state(game, rnd, st),
            "manifest": {k: v for k, v in man.items() if k != "takes"},
            "takes": [take_view(game, rnd, e) for e in entries],
            "review": data, "known": known, "human": human, "ledger": ledger,
            "report_md": _rel(game, rnd, "feedback/report.md") if os.path.exists(os.path.join(fbd, "report.md")) else None,
            "changed": max(_mtime(os.path.join(fbd, "findings.json")), _mtime(qc.ledger_path(game)),
                           _mtime(os.path.join(rd, "manifest.json")))}


def submit(body):
    """A review from the page: validated, written to out/qc_site/human/<game>/round-NN/<stamp>.json,
    and taken into the ledger. Returns the import's result; raises ValueError."""
    game, rnd = str(body.get("game") or ""), int(body.get("round") or 0)
    if game not in games() or rnd not in rounds(game):
        raise ValueError("no round %s of %s" % (rnd, game))
    verdicts = [v for v in body.get("verdicts", []) if v.get("verdict") or v.get("comment") or v.get("done") or v.get("reopen")]
    new = [f for f in body.get("new_findings", []) if str(f.get("what", "")).strip()]
    if not verdicts and not new and not str(body.get("note", "")).strip():
        raise ValueError("nothing to submit")
    d = os.path.join(qc.HUMAN, game, qc.round_name(rnd))
    os.makedirs(d, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    path = os.path.join(d, stamp + ".json")
    write_json(path, {"game": game, "round": rnd, "submitted_at": datetime.datetime.now().isoformat(timespec="seconds"),
                      "verdicts": verdicts, "new_findings": new, "note": str(body.get("note", ""))})
    try:
        res = qc.human_import(path)
    except ValueError:
        os.replace(path, path + ".rejected")
        raise
    res["file"] = path
    return res


# --- the server ----------------------------------------------------------------------------------
LOGIN = """<!doctype html><meta charset=utf-8><title>QC</title><body style="font:16px system-ui;margin:3em">
<form method=post action=/login><p>QC site token (in ~/.config/qc-site/token):</p>
<input name=token type=password size=40 autofocus> <button>Open</button></form>"""


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "qc-site"

    def log_message(self, fmt, *args):
        if os.environ.get("QC_SITE_LOG"):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    # auth
    def _authed(self):
        c = self.headers.get("Cookie") or ""
        for part in c.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "qc_token" and secrets.compare_digest(v, self.server.token):
                return True
        return secrets.compare_digest(self.headers.get("X-QC-Token") or "", self.server.token)

    def _send(self, code, body, ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _cookie(self):
        return {"Set-Cookie": "qc_token=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000" % self.server.token}

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(n, 5_000_000))
        if u.path == "/login":
            tok = urllib.parse.parse_qs(raw.decode("utf-8", "replace")).get("token", [""])[0].strip()
            if secrets.compare_digest(tok, self.server.token):
                return self._send(303, "", "text/plain", dict(self._cookie(), Location="/"))
            return self._send(403, LOGIN, "text/html; charset=utf-8")
        if not self._authed():
            return self._send(403, {"error": "not signed in"})
        if u.path == "/api/submit":
            try:
                res = submit(json.loads(raw.decode("utf-8")))
            except (ValueError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            return self._send(200, res)
        return self._send(404, {"error": "not found"})

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if "token" in q:
            if secrets.compare_digest(q["token"][0], self.server.token):
                return self._send(303, "", "text/plain", dict(self._cookie(), Location=u.path or "/"))
            return self._send(403, LOGIN, "text/html; charset=utf-8")
        if not self._authed():
            if u.path.startswith(("/api/", "/files/")):
                return self._send(403, {"error": "not signed in"})
            return self._send(200, LOGIN, "text/html; charset=utf-8")
        try:
            if u.path in ("/", "/index.html"):
                return self._file(os.path.join(STATIC, "index.html"))
            if u.path.startswith("/static/"):
                return self._file(self._inside(STATIC, u.path[len("/static/"):]))
            if u.path == "/api/index":
                return self._send(200, index())
            if u.path == "/api/round":
                v = round_view(q.get("game", [""])[0], int(q.get("round", ["0"])[0]))
                return self._send(200 if v else 404, v or {"error": "no such round"})
            if u.path == "/api/ledger":
                g = q.get("game", [""])[0]
                if g not in games():
                    return self._send(404, {"error": "no such game"})
                led = qc.load_ledger(g)
                for e in led["findings"].values():
                    e["status"] = qc._status(e)
                return self._send(200, led)
            if u.path.startswith("/files/"):
                parts = urllib.parse.unquote(u.path[len("/files/"):]).split("/", 2)
                if len(parts) < 3 or parts[0] not in games() or not ROUND_RE.fullmatch(parts[1]):
                    return self._send(404, {"error": "not found"})
                return self._file(self._inside(os.path.join(qc.ROOT, parts[0], parts[1]), parts[2]))
        except PermissionError:
            return self._send(403, {"error": "outside the site's folders"})
        except FileNotFoundError:
            return self._send(404, {"error": "not found"})
        return self._send(404, {"error": "not found"})

    @staticmethod
    def _inside(base, rel):
        base = os.path.realpath(base)
        p = os.path.realpath(os.path.join(base, rel))
        if p != base and not p.startswith(base + os.sep):
            raise PermissionError(rel)
        return p

    def _file(self, path):
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if path.endswith((".md", ".jsonl")):
            ctype = "text/plain; charset=utf-8"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        code = 200
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            try:
                if a:
                    start, end = int(a), (int(b) if b else size - 1)
                else:
                    start, end = max(0, size - int(b)), size - 1
            except ValueError:
                start, end = 0, size - 1
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-cache" if "/static/" in self.path or self.path in ("/", "/index.html")
                         else "max-age=300")
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(host="0.0.0.0", port=8765):
    srv = Server((host, port), Handler)
    srv.token = token()
    return srv


def serve(host="0.0.0.0", port=8765):
    """Runs the site until SIGTERM (process-host moving to a new job), then exits 143."""
    os.makedirs(qc.SITE, exist_ok=True)
    srv = make_server(host, port)
    node = socket.gethostname()
    write_json(ADDRESS, {"node": node, "fqdn": socket.getfqdn(), "port": port, "pid": os.getpid(),
                         "started": datetime.datetime.now().isoformat(timespec="seconds")})
    print("QC site on %s:%d (pid %d); capture qc site --url for how to reach it" % (node, port, os.getpid()), flush=True)

    def stop(signum, frame):
        threading.Thread(target=srv.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        srv.server_close()
    print("QC site stopped", flush=True)
    sys.exit(143)


def url_text():
    if not os.path.exists(ADDRESS):
        return "the QC site has not started yet (process-host status; capture qc site)"
    a = read_json(ADDRESS)
    return ("QC site: %(node)s:%(port)d (started %(started)s, pid %(pid)d)\n"
            "  VS Code: Ports panel -> Forward a Port -> %(node)s:%(port)d, then open http://localhost:<the local port>\n"
            "  ssh:     ssh -L %(port)d:%(node)s:%(port)d <the login node>, then open http://localhost:%(port)d\n"
            "  first visit: add ?token=<the token in ~/.config/qc-site/token> to the URL (kept as a cookie)" % a)
