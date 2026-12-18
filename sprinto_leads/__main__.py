import argparse
import functools
import http.server
from pathlib import Path

from . import config
from .pipeline import discover_only, run

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser(prog="python -m sprinto_leads")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="discover, qualify and find contacts; writes data/leads.json")
    r.add_argument("--max", type=int, default=config.MAX_COMPANIES, help="companies to research (default 15)")
    r.add_argument("--days", type=int, default=config.NEWS_WINDOW_DAYS, help="news window in days (default 30)")
    r.add_argument("--domains", help="skip discovery: comma-separated websites, e.g. acme.com,foo.io")
    r.add_argument("--out", default=str(ROOT / "data"))
    d = sub.add_parser("discover", help="daily: bank today's funding headlines into data/headline_pool.json")
    d.add_argument("--days", type=int, default=config.NEWS_WINDOW_DAYS)
    d.add_argument("--out", default=str(ROOT / "data"))
    s = sub.add_parser("serve", help="open the dashboard at http://localhost:8000/dashboard/")
    s.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    if a.cmd == "run":
        doms = [d.strip() for d in a.domains.split(",") if d.strip()] if a.domains else None
        run(Path(a.out), a.max, a.days, doms)
    elif a.cmd == "discover":
        discover_only(Path(a.out), a.days)
    else:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
        print(f"Dashboard: http://localhost:{a.port}/dashboard/")
        http.server.ThreadingHTTPServer(("127.0.0.1", a.port), handler).serve_forever()


if __name__ == "__main__":
    main()
