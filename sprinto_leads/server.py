"""Dashboard server: static files plus a small JSON API for the review queue."""
import functools
import http.server
import json
from pathlib import Path

from .llm import LLM
from .review import Reviewer

ROOT = Path(__file__).resolve().parent.parent


def load(data_dir: Path):
    live = data_dir / "leads.json"
    if live.exists():
        return json.loads(live.read_text()), data_dir, False
    demo = ROOT / "examples"
    return json.loads((demo / "demo_leads.json").read_text()), demo, True


def serve(port: int, data_dir: Path, llm=None):
    run, store_dir, demo = load(data_dir)
    reviewer = Reviewer(store_dir, run["leads"], llm or LLM(), read_only=demo)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code: int, obj):
            body = json.dumps(obj, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/api/state"):
                return self._json(200, {"run": run, **reviewer.state()})
            if self.path in ("/", ""):
                self.send_response(302)
                self.send_header("Location", "/dashboard/")
                return self.end_headers()
            if not (self.path.startswith("/dashboard/") or self.path.startswith("/docs/")):
                return self.send_error(404)   # never serve data/ or the code over HTTP
            return super().do_GET()

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 200_000:
                    return self._json(413, {"error": "too large"})
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/api/review":
                    rec = reviewer.review(body.get("lead_id", ""), body.get("action", ""), body.get("subject", ""),
                                          body.get("body", ""), body.get("reason", ""))
                    return self._json(200, {"record": rec})
                if self.path == "/api/redraft":
                    reviewer.redraft(body.get("lead_id", ""))
                    return self._json(202, {"queued": True})
                return self._json(404, {"error": "unknown endpoint"})
            except PermissionError as e:
                return self._json(409, {"error": str(e)})
            except (KeyError, ValueError) as e:
                return self._json(400, {"error": str(e).strip("'")})

    handler = functools.partial(Handler, directory=str(ROOT))
    print(f"Dashboard: http://localhost:{port}/dashboard/" + ("   (demo data, read-only)" if demo else ""))
    http.server.ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()
