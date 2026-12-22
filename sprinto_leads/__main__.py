import argparse
import os
from pathlib import Path

from . import config
from .pipeline import discover_only, run

ROOT = Path(__file__).resolve().parent.parent


def evals(a) -> int:
    """Run the evals; the exit code is 1 when a Critical case fails."""
    import json
    from . import evals as ev
    from .llm import LLM
    last = Path(a.data) / "evals.json"
    previous = json.loads(last.read_text()) if last.exists() else None
    rep = ev.run(None if a.only == "code" else LLM(), a.only or "", previous, names=a.case)
    ships = rep["ships"]
    for s, n in rep["score"].items():
        print(f"{s:<9} {n['passed']} of {n['total']}")
    print("Critical all pass" if rep["ships"] else "NOT READY: a Critical case failed or did not run")
    full = a.only in (None, "failed") and not a.case
    if a.case and previous:                            # one case run again: its newest result goes into the kept table
        new = {r["id"]: r for r in rep["results"]}
        rep = {**previous, **ev.report([new.get(r["id"], r) for r in previous["results"]], cost_usd=previous.get("cost_usd"))}
        full = True
    if full:                                           # a full picture: keep it, and write the table
        last.parent.mkdir(parents=True, exist_ok=True)
        tmp = last.with_suffix(".tmp")
        tmp.write_text(json.dumps(rep, indent=1))
        os.replace(tmp, last)                          # the dashboard may be reading it
        (ROOT / "docs" / "EVALS.md").write_text(ev.markdown(rep), encoding="utf-8")
    return 0 if ships else 1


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
    fe = sub.add_parser("find-emails", help="look up the contact's email in Hunter.io for leads already on the list (at most 2 searches each)")
    fe.add_argument("domains", nargs="*", help="websites, e.g. acme.com; default: every qualified lead without a verified email")
    fe.add_argument("--data", default=os.environ.get("LEADS_DATA_DIR", str(ROOT / "data")))
    e = sub.add_parser("evals", help="run the test table against the real agent and report by severity")
    e.add_argument("--code", action="store_const", const="code", dest="only", help="only the cases that need no model")
    e.add_argument("--failed", action="store_const", const="failed", dest="only", help="only last time's failures, on different test data")
    e.add_argument("--fresh", action="store_const", const="fresh", dest="only", help="every case that has a second version, on that version")
    e.add_argument("--case", action="append", default=[], help="one case by id (repeatable)")
    e.add_argument("--data", default=os.environ.get("LEADS_DATA_DIR", str(ROOT / "data")))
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
    elif a.cmd == "find-emails":
        from .find_emails import main as find_emails
        find_emails(Path(a.data), a.domains)
    elif a.cmd == "evals":
        raise SystemExit(evals(a))
    elif a.cmd == "discover":
        discover_only(Path(a.out), a.days)
    else:
        from .server import serve
        serve(a.port, Path(a.data), host=a.host)


if __name__ == "__main__":
    main()
