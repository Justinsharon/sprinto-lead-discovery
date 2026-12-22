"""Trigger -> Input -> Processing/AI -> Output. Writes data/leads.json for the dashboard."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .contacts import find_contact
from .discovery import (fill_rounds, headline_key, read_feeds, registrable, resolve, rubric1, save_triage, triage,
                        unlisted_first, update_pool)
from .evidence_map import ROWS
from .fetch import Fetcher, working_on
from .feedback import Store
from .hunter import Hunter, enrich
from .review import DraftBook, draft_pending
from .llm import LLM
from .research import research
from .scoring import keep_previous, rank

TRACE: list = []   # the research replay: every step of a run, in order, with its time and company


def log(msg, phase="run", lead=None, **detail):
    print(time.strftime("%H:%M:%S"), msg, flush=True)
    TRACE.append({"at": round(time.time(), 2), "phase": phase, "lead": lead, "msg": msg.strip(), **detail})


def discover_only(out_dir: Path, days: int) -> int:
    """Daily job: bank today's headlines so the Monday run sees the whole week."""
    pool = update_pool(out_dir / "headline_pool.json", read_feeds(Fetcher(), days), days)
    log(f"headline pool: {len(pool)} headlines from the last {days} days")
    return len(pool)


def study(t: dict, fetcher, llm, hunter) -> dict:
    """One company: research, score, then the decision-maker and email if it passed."""
    working_on(t["company"])
    if not t["domain"]:
        return {**t, "verdict": "unresolved", "short_circuit": "company website not found",
                "flags": ["add the domain by hand and re-run with --domains"], "fields": {}, "pages": [],
                "rejected": [], "fetches_used": 0, "score": None}
    log(f"researching {t['company']} ({t['domain']})", "research", t["company"])
    try:
        lead = research(t, fetcher, llm)
    except Exception as e:  # one bad site must not stop the Monday list
        lead = {**t, "verdict": "unresolved", "short_circuit": f"error: {e}", "flags": [], "fields": {},
                "pages": [], "rejected": [], "fetches_used": 0, "score": None}
    if lead["verdict"] in ("qualify", "review"):
        try:
            lead.update(find_contact(lead, fetcher, llm))
        except Exception as e:
            lead.update(contact=None, alternates=[], needs_human=True, email=None, contact_error=str(e))
        log(f"  contact: {(lead.get('contact') or {}).get('name') or 'none found on the site'}", "contact",
            t["company"], title=(lead.get("contact") or {}).get("title"), rung=(lead.get("contact") or {}).get("rung"),
            pages=[p.get("url") if isinstance(p, dict) else p for p in lead.get("contact_pages") or []][:8])
        got = enrich(lead, hunter)          # Hunter.io: more people, verified work emails
        log(f"  email: {(got.get('email') or {}).get('address') and 'found' or 'not found'} "
            f"({(got.get('email') or {}).get('method') or got['hunter'].get('note') or ''})", "email", t["company"])
        lead.update(got)
    lead["status"] = "not_contacted"
    lead.pop("article_text", None)
    log(f"  -> {lead['verdict']} {(lead.get('score') or {}).get('total', '')} "
        f"{(lead.get('contact') or {}).get('name', '')}", "score", t["company"], verdict=lead["verdict"],
        score=(lead.get("score") or {}).get("total"), short_circuit=lead.get("short_circuit"),
        fields={k: (v.get("value") if isinstance(v, dict) else v) for k, v in (lead.get("fields") or {}).items()})
    return lead


def ready_to_email(out_dir: Path, leads: list[dict], keep: bool) -> int:
    """Qualified companies with a contact that were not emailed yet: this run's, plus the ones kept from before."""
    ok = {l["domain"] for l in leads if l.get("verdict") == "qualify" and l.get("contact")}
    seen = {l.get("domain") for l in leads}
    if keep:
        try:
            old = json.loads((out_dir / "leads.json").read_text()).get("leads") or []
        except (OSError, ValueError):
            old = []
        ok |= {l["domain"] for l in old if l.get("verdict") == "qualify" and l.get("contact") and l.get("domain") not in seen}
    try:
        drafts = json.loads((out_dir / "drafts.json").read_text())
    except (OSError, ValueError):
        drafts = {}
    return sum(1 for d in ok if (drafts.get(d) or {}).get("status") != "sent")


def run(out_dir: Path, max_companies: int, days: int, domains: list[str] | None = None, keep: bool = False,
        fetcher=None, llm=None, targets: list[dict] | None = None, extra: dict | None = None,
        hunter=None) -> Path:
    fetcher, llm = fetcher or Fetcher(), llm or LLM()
    hunter = hunter or Hunter()
    started = datetime.now(timezone.utc)
    TRACE.clear()
    backlog, find_sites = [], None          # companies that passed Rubric 1 but were not researched yet
    discovery = {"mode": "domains" if domains else "funding_feeds"}

    if targets is not None:   # injected (tests, demo)
        discovery.update(extra or {})
        rubric1_dropped = []
    elif domains:
        targets = []
        for d in domains:
            host = urlparse(d if "//" in d else "//" + d).netloc
            dom = registrable(host) if host else ""
            targets.append({"company": dom.split(".")[0].title() if dom else d, "domain": dom or None,
                            "domain_source": "given in the input list", "news": {}, "article_text": ""})
        rubric1_dropped = []
    else:
        pool_path, read_path = out_dir / "headline_pool.json", out_dir / "feeds_read.json"
        try:        # headlines banked by an earlier run that read at least this far back
            covered = json.loads(read_path.read_text())["days"] >= days
            known = {headline_key(p["headline"]) for p in json.loads(pool_path.read_text())} if covered else set()
        except (OSError, ValueError, KeyError, TypeError):
            known = set()
        fresh = read_feeds(fetcher, days, known)
        items = update_pool(pool_path, fresh, days)
        new = [i for i in items if not i.get("triage")]
        log(f"feeds: {len(new)} new headlines; pool holds {len(items)} from the last {days} days", "discover",
            feeds=sorted({i.get("feed") or i.get("source") or "" for i in fresh}))
        rows = [{**{k: v for k, v in i.items() if k != "triage"}, **i["triage"]} for i in items if i.get("triage")]
        rows += triage(new, llm)
        if items and not rows:
            raise SystemExit("the model answered none of the headline batches (see the errors above: check "
                             "ANTHROPIC_API_KEY). Nothing written: the dashboard keeps the leads it has.")
        n = fill_rounds(rows, fetcher, llm)
        if n:
            log(f"rubric 1: round read from the funding article for {n} headlines that did not name it", "rubric1")
        save_triage(pool_path, items, rows)
        if fresh:
            read_path.write_text(json.dumps({"days": days}))
        kept, rubric1_dropped = rubric1(rows)
        if keep and (out_dir / "leads.json").exists():
            kept = unlisted_first(kept, json.loads((out_dir / "leads.json").read_text()).get("leads") or [])
        log(f"rubric 1: {len(kept)} Series A-C B2B software companies, {len(rubric1_dropped)} headlines dropped", "rubric1",
            kept=[r.get("company") for r in kept][:50])
        discovery.update(headlines=len(items), passed_rubric1=len(kept))
        def find_site(row):
            working_on(row.get("company") or "")
            t = resolve(row, fetcher, llm)
            log(f"  {t['company']}: domain {t['domain'] or 'NOT FOUND'}", "resolve", t["company"],
                headline=(t.get("news") or {}).get("headline"), domain_source=t.get("domain_source"))
            return t
        def find_sites(rows):
            with ThreadPoolExecutor(config.WORKERS) as ex:
                return list(ex.map(find_site, rows))
        targets, backlog = find_sites(kept[:max_companies]), kept[max_companies:]

    def study_all(ts):
        with ThreadPoolExecutor(config.WORKERS) as ex:     # the companies at once: the slowest sets the time
            return list(ex.map(lambda t: study(t, fetcher, llm, hunter), ts))
    leads = study_all(targets[:max_companies])
    for _ in range(config.EXTRA_PASSES):
        have = ready_to_email(out_dir, leads, keep)
        if have >= config.MIN_QUALIFIED or not backlog:
            break
        more, backlog = backlog[:config.EXTRA_COMPANIES], backlog[config.EXTRA_COMPANIES:]
        log(f"only {have} qualified companies ready to email, {config.MIN_QUALIFIED} needed: another pass over {len(more)} more")
        leads += study_all(find_sites(more))

    rank(leads)
    report = {
        **({"demo": True} if (extra or {}).get("demo") else {}),
        "generated_at": started.isoformat(),
        "duration_s": round((datetime.now(timezone.utc) - started).total_seconds()),
        "discovery": discovery,
        "limits": {"research_fetches": config.MAX_RESEARCH_FETCHES, "contact_fetches": config.MAX_CONTACT_FETCHES,
                   "qualify_at": config.QUALIFY_AT, "review_at": config.REVIEW_AT,
                   "news_window_days": days, "max_companies": max_companies},
        "hunter": {"calls": hunter.calls, "max_calls": hunter.max_calls, "note": hunter.disabled_reason},
        "llm": {"calls": llm.calls, "cost_usd": round(llm.cost_usd, 4),
                "models": [config.MODEL_FAST, config.MODEL_SMART]},
        "evidence_map": [r.__dict__ for r in ROWS],
        "leads": leads,
        "rubric1_dropped": [{k: r.get(k) for k in ("headline", "company", "round", "rubric1_drop", "url")}
                            for r in rubric1_dropped][:200],
        "fetch_log": fetcher.log,
        "trace": sorted(TRACE + [{"at": f.get("at"), "phase": "fetch", "lead": f.get("lead") or None,
                                  "msg": f"{'read' if f.get('ok') else 'could not read'} {f['url']}",
                                  "status": f.get("status"), "reason": f.get("reason")}
                                 for f in fetcher.log if f.get("at")], key=lambda e: e["at"] or 0),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    if not (extra or {}).get("demo"):
        (out_dir / "runs").mkdir(exist_ok=True)
    path = out_dir / ("demo_leads.json" if (extra or {}).get("demo") else "leads.json")
    if keep and path.exists() and not (extra or {}).get("demo"):
        report = keep_previous(report, json.loads(path.read_text()))
        log(f"kept {report['kept_previous']} companies from the earlier list")
    text = json.dumps(report, indent=1, default=str)
    if not leads and path.exists():   # a run that found nothing never replaces a list that has companies
        if json.loads(path.read_text()).get("leads"):
            (out_dir / "runs" / f"{started:%Y%m%d-%H%M%S}.json").write_text(text)
            log(f"no companies found: {path} left as it was (this run is in runs/)")
            return path
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)   # atomic: a running dashboard never reads a half-written file
    if not (extra or {}).get("demo"):
        try:                    # the history of every company found; it must never stop a run
            from .leaddb import record
            log(f"database: {record(out_dir, report)} companies seen for the first time (leads.sqlite)")
        except Exception as e:
            log(f"database not updated: {e}")
    if not (extra or {}).get("demo"):
        (out_dir / "runs" / f"{started:%Y%m%d-%H%M%S}.json").write_text(text)
    log(f"wrote {path}  ({len(leads)} companies, {llm.calls} LLM calls, ${llm.cost_usd:.3f}, "
        f"{hunter.calls} Hunter calls)")
    # Act: first drafts for every lead with a contact, using everything learned so far
    store = Store(out_dir / "feedback.json")
    n = draft_pending(leads, DraftBook(out_dir / "drafts.json"),
                      store, llm, log)
    log(f"{n} drafts waiting for review (nothing is sent)")
    if path.exists():
        os.utime(path)      # tell a running dashboard the drafts are written too, so it reloads once more
    return path
