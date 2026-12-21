"""Dashboard server: static files plus a small JSON API for the review queue."""
import base64
import functools
import hmac
import http.server
import json
import os
import posixpath
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from .llm import LLM
from .metrics import compute
from .review import REPLY_STATUS, Reviewer

ROOT = Path(__file__).resolve().parent.parent


def load(data_dir: Path):
    live = data_dir / "leads.json"
    if live.exists():
        return json.loads(live.read_text()), data_dir, False
    demo = ROOT / "examples"
    return json.loads((demo / "demo_leads.json").read_text()), demo, True


def check_auth(header: str | None, user: str, password: str) -> bool:
    """HTTP Basic auth, compared in constant time."""
    if not header or not header.startswith("Basic "):
        return False
    try:
        got_user, _, got_pw = base64.b64decode(header[6:], validate=True).partition(b":")
    except ValueError:
        return False
    # compare bytes: compare_digest raises on non-ASCII str, which would turn a bad login into a 500
    return hmac.compare_digest(got_user, user.encode()) & hmac.compare_digest(got_pw, password.encode())


def serve(port: int, data_dir: Path, llm=None, host: str | None = None):
    host = host or os.environ.get("LEADS_HOST", "127.0.0.1")
    user = os.environ.get("LEADS_DASHBOARD_USER", "growth")
    password = os.environ.get("LEADS_DASHBOARD_PASSWORD", "")
    # who the drafts go out from: set on the host, never in this public repo
    sender = {"name": os.environ.get("LEADS_FROM_NAME", "").strip(),
              "email": os.environ.get("LEADS_FROM_EMAIL", "").strip()}
    if host not in ("127.0.0.1", "localhost", "::1") and not password:
        # the dashboard shows real people's names and emails: never expose it without a login
        raise SystemExit(f"refusing to listen on {host} without LEADS_DASHBOARD_PASSWORD set")
    llm = llm or LLM()
    live, lock = data_dir / "leads.json", threading.Lock()
    cur = {}
    sched = {}

    def scheduler():
        """Sequence 2, created on first use so a server without the LangGraph extras still serves the review queue."""
        if "s" not in sched:
            from .sequence2 import Scheduler
            sched["s"] = Scheduler(data_dir, llm)
        return sched["s"]

    cal_check = {}

    def calendly_status() -> dict:
        """Does the token actually work? Asked of Calendly at most every 10 minutes, never per poll."""
        from .calendly import Calendly
        c = Calendly()
        if not c.configured:
            return {"ok": False, "detail": "no token set"}
        if time.monotonic() - cal_check.get("at", -1e9) > 600:
            try:
                et = c.event_type()
                cal_check["status"] = {"ok": True, "detail": et.get("name") or "event type found"}
            except Exception as e:
                cal_check["status"] = {"ok": False, "detail": str(e)[:160]}
            cal_check["at"] = time.monotonic()
        return cal_check["status"]

    def s2_config():
        from . import config
        from .calendly import Calendly
        return {"calendly": Calendly().configured, "calendly_status": calendly_status(), "timezone": config.TIMEZONE,
                "work_hours": config.WORK_HOURS, "meeting_minutes": config.MEETING_MINUTES,
                "silence_days": config.SILENCE_DAYS, "max_rounds": config.MAX_ROUNDS}

    def current():
        """(run, reviewer), reloaded when a new pipeline run rewrites leads.json, so a run started on
        the host (first boot, or `python -m sprinto_leads run` in a shell) shows up without a restart."""
        mtime = live.stat().st_mtime if live.exists() else None
        with lock:
            if not cur or cur["mtime"] != mtime:
                run, store_dir, demo = load(data_dir)
                cur.update(mtime=mtime, run=run, demo=demo,
                           reviewer=Reviewer(store_dir, run["leads"], llm, read_only=demo))
            return cur["run"], cur["reviewer"]

    run, reviewer = current()
    demo = cur["demo"]

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _authorized(self) -> bool:
            if not password or check_auth(self.headers.get("Authorization"), user, password):
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Sprinto leads", charset="UTF-8"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False

        def _json(self, code: int, obj):
            body = json.dumps(obj, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_HEAD(self):   # the stock handler would serve files without the checks in do_GET
            if not self._authorized():
                return
            self.send_error(405)

        def do_GET(self):
            if self.path == "/healthz":   # the host's health check sends no login; it reveals nothing
                return self._json(200, {"ok": True})
            if not self._authorized():
                return
            if self.path.startswith("/api/state"):
                run, reviewer = current()
                s2 = {} if reviewer.read_only else scheduler().state()
                crm = [] if reviewer.read_only else scheduler().crm()
                rs = reviewer.state()
                return self._json(200, {"run": run, "sender": sender, **rs, "s2": s2, "s2_config": s2_config(),
                                        "crm": crm, "metrics": compute(run, rs["drafts"], s2, crm, datetime.now(timezone.utc))})
            if self.path in ("/", ""):
                self.send_response(302)
                self.send_header("Location", "/dashboard/")
                return self.end_headers()
            clean = posixpath.normpath(urllib.parse.unquote(self.path.split("?", 1)[0].split("#", 1)[0]))
            if not (clean.startswith("/dashboard/") or clean.startswith("/docs/") or clean == "/dashboard"):
                return self.send_error(404)   # never serve data/ or the code over HTTP
            return super().do_GET()

        def do_POST(self):
            if not self._authorized():
                return
            # The browser re-sends Basic credentials on any request, including a form another site submits.
            # Requiring JSON forces a CORS preflight, which this server never approves.
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return self._json(415, {"error": "send application/json"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 200_000:
                    return self._json(413, {"error": "too large"})
                body = json.loads(self.rfile.read(n) or b"{}")
                _, reviewer = current()
                if self.path == "/api/review":
                    rec = reviewer.review(body.get("lead_id", ""), body.get("action", ""), body.get("subject", ""),
                                          body.get("body", ""), body.get("reason", ""), body.get("to") or "")
                    return self._json(200, {"record": rec})
                if self.path == "/api/sent":
                    reviewer.mark_sent(body.get("lead_id", ""), body.get("to") or "")
                    return self._json(200, {"ok": True})
                if self.path == "/api/reply":
                    reviewer.set_reply(body.get("lead_id", ""), body.get("reply_status") or "")
                    return self._json(200, {"ok": True})
                if self.path.startswith("/api/s2/"):
                    if reviewer.read_only:
                        raise PermissionError("demo data is read-only")
                    lid, s = body.get("lead_id", ""), scheduler()
                    if self.path == "/api/s2/reply":
                        d = reviewer.book.data.get(lid) or {}
                        sent = None
                        if d.get("status") == "sent":
                            sent = {"to": (d.get("sent") or {}).get("to"), "subject": (d.get("final") or {}).get("subject")}
                        v = s.reply(lid, body.get("text") or "", reviewer.lead(lid), sent)
                        if v.get("reply_status") in REPLY_STATUS and d.get("status") == "sent":
                            reviewer.set_reply(lid, v["reply_status"])   # keep Sequence 1's field in step
                    elif self.path == "/api/s2/approve_send":
                        v = s.resume(lid, "approve_send", {k: body[k] for k in ("subject", "body", "cancel") if k in body})
                    elif self.path == "/api/s2/booking":
                        v = s.resume(lid, "approve_booking", {"taken": bool(body.get("taken"))})
                    else:
                        return self._json(404, {"error": "unknown endpoint"})
                    return self._json(200, {"thread": v})
                if self.path == "/api/redraft":
                    reviewer.redraft(body.get("lead_id", ""))
                    return self._json(202, {"queued": True})
                return self._json(404, {"error": "unknown endpoint"})
            except PermissionError as e:
                return self._json(409, {"error": str(e)})
            except (KeyError, ValueError) as e:
                return self._json(400, {"error": str(e).strip("'")})

    handler = functools.partial(Handler, directory=str(ROOT))
    print(f"Dashboard: http://{host}:{port}/dashboard/" + ("   (demo data, read-only)" if demo else "")
          + ("   (login required)" if password else ""), flush=True)
    http.server.ThreadingHTTPServer((host, port), handler).serve_forever()
