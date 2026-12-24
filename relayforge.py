"""RelayForge — a local webhook delivery lab with durable SQLite state."""
import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
TYPES = ("order.created", "invoice.paid", "customer.updated")
MODES = ("healthy", "flaky", "offline")
MAX_BODY = 16_384
MAX_ATTEMPTS = 3


class RelayError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def sign(secret, timestamp, raw):
    return hmac.new(secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()


def verify(secret, timestamp, signature, raw, now=None):
    try:
        ts = int(timestamp)
        if abs((time.time() if now is None else now) - ts) > 300:
            return False
        return hmac.compare_digest(sign(secret, timestamp, raw), signature)
    except (ValueError, TypeError):
        return False


def validate(event):
    if not isinstance(event, dict) or set(event) != {"id", "type", "data"}:
        raise RelayError(422, "Expected id, type and data.")
    if not isinstance(event["id"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", event["id"]):
        raise RelayError(422, "Invalid event ID.")
    if event["type"] not in TYPES or not isinstance(event["data"], dict):
        raise RelayError(422, "Unsupported event type or invalid data.")
    if set(event["data"]) != {"reference", "amount_cents"}:
        raise RelayError(422, "Expected reference and amount_cents.")
    ref, amount = event["data"]["reference"], event["data"]["amount_cents"]
    if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", ref):
        raise RelayError(422, "Invalid reference.")
    if type(amount) is not int or not 0 <= amount <= 100_000_000:
        raise RelayError(422, "Invalid amount_cents.")
    return event


class Relay:
    def __init__(self, db, secret, clock=time.time):
        self.db, self.secret, self.clock = str(db), secret, clock
        with self.conn() as c:
            c.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS events(
              id TEXT PRIMARY KEY, type TEXT, payload TEXT, status TEXT,
              attempts INTEGER DEFAULT 0, next_at REAL, created REAL, updated REAL,
              replays INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS timeline(
              id INTEGER PRIMARY KEY, event_id TEXT, at REAL, action TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS stats(key TEXT PRIMARY KEY, value INTEGER);
            CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT);
            INSERT OR IGNORE INTO config VALUES('mode','healthy');
            CREATE INDEX IF NOT EXISTS events_created_idx ON events(created DESC, id DESC);
            CREATE INDEX IF NOT EXISTS events_status_idx ON events(status, created DESC);
            CREATE INDEX IF NOT EXISTS timeline_event_idx ON timeline(event_id, id);
            """)
    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.db, timeout=5)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def note(self, c, event_id, action, detail):
        c.execute("INSERT INTO timeline(event_id,at,action,detail) VALUES(?,?,?,?)",
                  (event_id, self.clock(), action, detail))

    def bump(self, c, metric):
        c.execute("INSERT INTO stats VALUES(?,1) ON CONFLICT(key) DO UPDATE SET value=value+1", (metric,))

    def ingest(self, raw, timestamp, signature):
        if not verify(self.secret, timestamp, signature, raw, self.clock()):
            with self.conn() as c:
                self.bump(c, "rejected")
            raise RelayError(401, "Signature missing, invalid or expired.")
        try:
            event = validate(json.loads(raw))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise RelayError(400, "Invalid JSON.") from None
        canonical = json.dumps(event, sort_keys=True, separators=(",", ":"))
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            old = c.execute("SELECT payload,status FROM events WHERE id=?", (event["id"],)).fetchone()
            if old:
                if old["payload"] != canonical:
                    raise RelayError(409, "Event ID already exists with different data.")
                self.bump(c, "duplicates")
                self.note(c, event["id"], "duplicate", "Existing event preserved; no second delivery")
                return {"id": event["id"], "duplicate": True}
            now = self.clock()
            c.execute("INSERT INTO events(id,type,payload,status,next_at,created,updated) VALUES(?,?,?,'queued',?,?,?)",
                      (event["id"], event["type"], canonical, now, now, now))
            self.note(c, event["id"], "accepted", "Signature verified • schema valid")
        return {"id": event["id"], "duplicate": False}

    def demo(self, kind=TYPES[0], duplicate=None):
        if duplicate is not None:
            if not isinstance(duplicate, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", duplicate):
                raise RelayError(422, "Invalid duplicate event ID.")
            with self.conn() as c:
                row = c.execute("SELECT payload FROM events WHERE id=?", (duplicate,)).fetchone()
            if row is None:
                raise RelayError(404, "Event not found.")
            raw = row[0].encode()
        else:
            raw = json.dumps({"id": "evt_" + uuid.uuid4().hex[:12], "type": kind,
                              "data": {"reference": "DEMO-" + uuid.uuid4().hex[:6].upper(), "amount_cents": 12900}}).encode()
        ts = str(int(self.clock()))
        return self.ingest(raw, ts, sign(self.secret, ts, raw))

    def mode(self, mode):
        if mode not in MODES:
            raise RelayError(422, "Invalid simulator mode.")
        with self.conn() as c:
            c.execute("UPDATE config SET value=? WHERE key='mode'", (mode,))

    def tick(self):
        """Atomic simulated delivery. Never makes an outbound request."""
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            now = self.clock()
            e = c.execute("SELECT * FROM events WHERE status IN ('queued','retrying') AND next_at<=? ORDER BY next_at LIMIT 1", (now,)).fetchone()
            if e is None:
                return False
            mode = c.execute("SELECT value FROM config WHERE key='mode'").fetchone()[0]
            attempt = e["attempts"] + 1
            self.bump(c, "attempts")
            if mode == "healthy" or (mode == "flaky" and attempt > 1):
                status, next_at, outcome = "delivered", None, "Simulated destination responded 200"
                self.bump(c, "successes")
            elif attempt >= MAX_ATTEMPTS:
                status, next_at, outcome = "dead-letter", None, "503 • retry budget exhausted"
            else:
                delay = 2 ** (attempt - 1)
                status, next_at, outcome = "retrying", now + delay, f"503 • retry scheduled in {delay}s"
            c.execute("UPDATE events SET status=?,next_at=?,attempts=?,updated=? WHERE id=?",
                      (status, next_at, attempt, now, e["id"]))
            self.note(c, e["id"], status, f"Attempt {attempt} · {outcome}")
        return True

    def replay(self, event_id):
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            result = c.execute("UPDATE events SET status='queued',attempts=0,next_at=?,updated=?,replays=replays+1 WHERE id=? AND status='dead-letter'",
                               (self.clock(), self.clock(), event_id))
            if not result.rowcount:
                raise RelayError(409, "Only dead-letter events can be replayed.")
            self.note(c, event_id, "replay", "Manual replay • fresh retry budget")

    def snapshot(self, query="", state="", sort="created", direction="desc", page=1, size=100):
        """Read one bounded log page, global counters and recent chart points atomically."""
        columns = {"created", "type", "status", "attempts"}
        states = {"", "queued", "retrying", "inprogress", "delivered", "dead-letter"}
        if sort not in columns or direction not in {"asc", "desc"} or state not in states:
            raise RelayError(422, "Invalid log sort or state.")
        if not 1 <= size <= 100 or not 1 <= page <= 1_000_000 or len(query) > 100:
            raise RelayError(422, "Invalid log query or page.")
        criteria, params = [], []
        if state == "inprogress":
            criteria.append("status IN ('queued', 'retrying')")
        elif state:
            criteria.append("status=?")
            params.append(state)
        if query:
            criteria.append("(instr(lower(id), lower(?))>0 OR instr(lower(type), lower(?))>0)")
            params.extend([query, query])
        where = " WHERE " + " AND ".join(criteria) if criteria else ""
        with self.conn() as c:
            c.execute("BEGIN")
            counts = {r[0]: r[1] for r in c.execute("SELECT status,COUNT(*) FROM events GROUP BY status")}
            stats = {r[0]: r[1] for r in c.execute("SELECT key,value FROM stats")}
            matching = c.execute("SELECT COUNT(*) FROM events" + where, params).fetchone()[0]
            pages = max(1, (matching + size - 1) // size)
            page = min(page, pages)
            # Stable tie-breakers keep rows ordered even when timestamps or statuses match.
            events = [dict(r) for r in c.execute(
                f"SELECT * FROM events{where} ORDER BY {sort} {direction}, id DESC LIMIT ? OFFSET ?",
                (*params, size, (page - 1) * size))]
            recent = [dict(r) for r in c.execute(
                "SELECT created,status FROM events ORDER BY created DESC,id DESC LIMIT 100")]
            mode = c.execute("SELECT value FROM config WHERE key='mode'").fetchone()[0]
            return {"counts": counts, "stats": stats, "events": events, "mode": mode,
                    "total": sum(counts.values()), "now": self.clock(), "recent": recent,
                    "matching": matching, "page": page, "pages": pages, "size": size}

    def detail(self, event_id):
        with self.conn() as c:
            row = c.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
            if row is None:
                raise RelayError(404, "Event not found.")
            return {"event": dict(row), "timeline": [dict(r) for r in c.execute(
                "SELECT * FROM timeline WHERE event_id=? ORDER BY id", (event_id,))]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def response(self, data, status=200, mime="application/json"):
        content = json.dumps(data).encode() if mime == "application/json" else data
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(content)

    def dispatch(self, method):
        try:
            # Reject requests addressed to arbitrary hosts and cross-origin browser mutations.
            permitted = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            if self.headers.get("Host") not in permitted:
                raise RelayError(403, "Local host only.")
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://" + host for host in permitted}:
                raise RelayError(403, "Origin not permitted.")
            parsed = urlparse(self.path)
            path = parsed.path
            relay = self.server.relay
            if method == "GET":
                assets = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8")}
                if path in assets:
                    f, mime = assets[path]
                    return self.response((ROOT / "static" / f).read_bytes(), mime=mime)
                if path == "/api/state":
                    try:
                        values = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=6)
                        if any(len(v) != 1 for v in values.values()) or set(values) - {"q","state","sort","direction","page","size"}:
                            raise ValueError()
                        args = {k: v[0] for k, v in values.items()}
                        args["query"] = args.pop("q", "")
                        for key in ("page", "size"):
                            if key in args:
                                args[key] = int(args[key])
                    except ValueError:
                        raise RelayError(422, "Invalid log parameters.") from None
                    return self.response(relay.snapshot(**args))
                if path == "/health":
                    return self.response({"ok": True})
                if path.startswith("/api/events/"):
                    return self.response(relay.detail(path.split("/")[-1]))
            elif method == "POST":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    raise RelayError(400, "Invalid content length.") from None
                if not 0 <= length <= MAX_BODY:
                    raise RelayError(413, "Request too large.")
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    raise RelayError(415, "JSON required.")
                raw = self.rfile.read(length)
                if path == "/api/webhooks":
                    result = relay.ingest(raw, self.headers.get("X-Relay-Timestamp", ""), self.headers.get("X-Relay-Signature", ""))
                    return self.response(result, 200 if result["duplicate"] else 202)
                try:
                    data = json.loads(raw or b"{}")
                    if not isinstance(data, dict):
                        raise ValueError()
                except (ValueError, UnicodeDecodeError):
                    raise RelayError(400, "Expected a JSON object.") from None
                if path == "/api/demo":
                    return self.response(relay.demo(data.get("type", TYPES[0]), data.get("duplicate")), 202)
                if path == "/api/mode":
                    relay.mode(data.get("mode"))
                    return self.response({"ok": True})
                if path.endswith("/replay") and path.startswith("/api/events/"):
                    relay.replay(path.split("/")[-2])
                    return self.response({"ok": True})
            raise RelayError(404, "Route not found.")
        except RelayError as e:
            self.response({"error": str(e)}, e.status)

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")


def serve(port, db, secret):
    relay = Relay(db, secret)
    stop = threading.Event()
    def worker():
        while not stop.is_set():
            if not relay.tick():
                stop.wait(0.15)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.relay = relay
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    print(f"RelayForge: http://127.0.0.1:{server.server_port} (local sandbox)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        thread.join(timeout=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8741)
    parser.add_argument("--db", default=str(ROOT / "relayforge.sqlite3"))
    args = parser.parse_args()
    serve(args.port, args.db, os.environ.get("RELAY_SECRET") or secrets.token_hex(32))
