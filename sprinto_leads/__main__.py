import argparse
import os
from pathlib import Path

from . import config
from .pipeline import discover_only, run

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser(prog="python -m sprinto_leads")
    ap.add_argument("--llm", choices=list(config.DEFAULT_MODELS),
                    help="model route (default: Claude if ANTHROPIC_API_KEY is set, Gemini if GEMINI_API_KEY is set, else OpenRouter)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="discover, qualify and find contacts; writes data/leads.json")
    r.add_argument("--max", type=int, default=config.MAX_COMPANIES, help="companies to research (default 15)")
    r.add_argument("--days", type=int, default=config.NEWS_WINDOW_DAYS, help="news window in days (default 30)")
    r.add_argument("--domains", help="skip discovery: comma-separated websites, e.g. acme.com,foo.io")
    r.add_argument("--out", default=os.environ.get("LEADS_DATA_DIR", str(ROOT / "data")))
    r.add_argument("--keep", action="store_true", help="add to the companies already in leads.json instead of replacing them")
    k = sub.add_parser("keep-previous", help="put the list a run replaced back, next to the run's own companies")
    k.add_argument("--data", default=os.environ.get("LEADS_DATA_DIR", str(ROOT / "data")))
    d = sub.add_parser("discover", help="daily: bank today's funding headlines into data/headline_pool.json")
    d.add_argument("--days", type=int, default=config.NEWS_WINDOW_DAYS)
    d.add_argument("--out", default=os.environ.get("LEADS_DATA_DIR", str(ROOT / "data")))
    s = sub.add_parser("serve", help="dashboard + review queue at http://localhost:8000/dashboard/")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    s.add_argument("--host", help="interface to listen on (default 127.0.0.1, or LEADS_HOST); "
                                  "anything else needs LEADS_DASHBOARD_PASSWORD")
    s.add_argument("--data", default=os.environ.get("LEADS_DATA_DIR", str(ROOT / "data")))
    m = sub.add_parser("import-state", help="move: copy the leads, drafts and lessons from a running dashboard")
    m.add_argument("url", help="the dashboard's address, e.g. https://sprinto-leads.onrender.com")
    m.add_argument("--data", default=os.environ.get("LEADS_DATA_DIR", str(ROOT / "data")))
    m.add_argument("--force", action="store_true", help="replace leads.json if there is one")
    sub.add_parser("db", help="save every run on disk into leads.sqlite and show what it holds").add_argument(
        "--data", default=os.environ.get("LEADS_DATA_DIR", str(ROOT / "data")))
    a = ap.parse_args()
    if a.llm:
        config.set_provider(a.llm)
    if a.cmd == "run":
        doms = [d.strip() for d in a.domains.split(",") if d.strip()] if a.domains else None
        run(Path(a.out), a.max, a.days, doms, keep=a.keep)
    elif a.cmd == "db":
        from .leaddb import backfill, summary
        print(f"{backfill(Path(a.data))} companies added; database holds {summary(Path(a.data))}")
    elif a.cmd == "keep-previous":
        from .runner import Runner
        print(Runner(Path(a.data)).merge_back())
    elif a.cmd == "import-state":
        from .import_state import main as import_state
        import_state(a.url, Path(a.data), a.force)
    elif a.cmd == "discover":
        discover_only(Path(a.out), a.days)
    else:
        from .server import serve
        serve(a.port, Path(a.data), host=a.host)


if __name__ == "__main__":
    main()
