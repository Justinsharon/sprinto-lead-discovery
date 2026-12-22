"""Every company the agent has ever found, in one SQLite file next to the other data (leads.sqlite).

leads.json stays what the dashboard reads; this keeps the history: when each company was first and last
found, how often, and what each run said about it. Each run is recorded once, so saving again is harmless."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .scoring import lead_key, recheck_certs

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,               -- the run's generated_at
  duration_s INTEGER, companies INTEGER, llm_calls INTEGER, cost_usd REAL, hunter_calls INTEGER,
  headlines INTEGER, passed_rubric1 INTEGER, saved_at TEXT
);
CREATE TABLE IF NOT EXISTS companies (
  domain TEXT PRIMARY KEY,
  company TEXT, verdict TEXT, score INTEGER,
  contact_name TEXT, contact_title TEXT, email TEXT, email_source TEXT, email_verified INTEGER,
  round TEXT, amount TEXT, news_headline TEXT, news_url TEXT,
  first_seen TEXT, last_seen TEXT, last_run TEXT, times_found INTEGER,
  lead_json TEXT                     -- the whole record: fields, quotes, pages, score signals
);
CREATE TABLE IF NOT EXISTS sightings (
  run_id TEXT, domain TEXT, verdict TEXT, score INTEGER,
  PRIMARY KEY (run_id, domain)
);
"""


def connect(data_dir: Path) -> sqlite3.Connection:
    db = sqlite3.connect(data_dir / "leads.sqlite", timeout=15)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def record(data_dir: Path, report: dict) -> int:
    """Save one run and its own companies (not those carried over from earlier lists). Returns the
    number of companies newly seen in this run."""
    if report.get("demo") or not report.get("generated_at"):
        return 0
    rid = report["generated_at"]
    leads = [l for l in report.get("leads") or [] if not l.get("carried_from")]
    db = connect(data_dir)
    try:
        with db:
            if db.execute("SELECT 1 FROM runs WHERE id = ?", (rid,)).fetchone():
                return 0
            d, llm, hun = report.get("discovery") or {}, report.get("llm") or {}, report.get("hunter") or {}
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
                       (rid, report.get("duration_s"), len(leads), llm.get("calls"), llm.get("cost_usd"), hun.get("calls"),
                        d.get("headlines"), d.get("passed_rubric1"), datetime.now(timezone.utc).isoformat(timespec="seconds")))
            fresh = 0
            for l in leads:
                k, c, e, n = lead_key(l), l.get("contact") or {}, l.get("email") or {}, l.get("news") or {}
                score = (l.get("score") or {}).get("total")
                db.execute("INSERT OR IGNORE INTO sightings VALUES (?,?,?,?)", (rid, k, l.get("verdict"), score))
                had = db.execute("SELECT first_seen, last_run, times_found FROM companies WHERE domain = ?", (k,)).fetchone()
                first = min(had["first_seen"], rid) if had else rid
                newest = not had or rid >= (had["last_run"] or "")
                fresh += not had
                if had and not newest:            # an older run saved late: count it, keep the newer research
                    db.execute("UPDATE companies SET first_seen = ?, times_found = times_found + 1 WHERE domain = ?", (first, k))
                    continue
                db.execute("INSERT OR REPLACE INTO companies VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (k, l.get("company"), l.get("verdict"), score, c.get("name"), c.get("title"), e.get("address"),
                            e.get("method") or e.get("source"), int(bool(e.get("verified"))), l.get("round") or n.get("round"),
                            l.get("amount") or n.get("amount"), n.get("headline"), n.get("url"), first, rid, rid,
                            (had["times_found"] if had else 0) + 1, json.dumps(l, default=str)))
            return fresh
    finally:
        db.close()


def backfill(data_dir: Path) -> int:
    """Save every run already on disk (runs/*.json, then leads.json with what it carried), oldest first."""
    reports = []
    for p in sorted((data_dir / "runs").glob("*.json")):
        try:
            reports.append(json.loads(p.read_text()))
        except (OSError, ValueError):
            continue
    live = data_dir / "leads.json"
    if live.exists():
        now = json.loads(live.read_text())
        for rid in sorted({l["carried_from"] for l in now.get("leads") or [] if l.get("carried_from")}):
            reports.append({"generated_at": rid, "leads": [{k: v for k, v in l.items() if k != "carried_from"}
                                                          for l in now["leads"] if l.get("carried_from") == rid]})
        reports.append(now)
    added = sum(record(data_dir, r) for r in sorted(reports, key=lambda r: r.get("generated_at") or ""))
    apply_rules(data_dir)
    return added


def apply_rules(data_dir: Path) -> None:
    """Bring saved companies up to today's scoring rules, so the counts match the dashboard's. The sightings
    keep what each run said at the time."""
    db = connect(data_dir)
    try:
        with db:
            for r in db.execute("SELECT domain, lead_json FROM companies").fetchall():
                lead = json.loads(r["lead_json"])
                recheck_certs([lead])
                now = json.dumps(lead, default=str)
                if now != r["lead_json"]:
                    db.execute("UPDATE companies SET verdict = ?, score = ?, lead_json = ? WHERE domain = ?",
                               (lead.get("verdict"), (lead.get("score") or {}).get("total"), now, r["domain"]))
    finally:
        db.close()


def summary(data_dir: Path) -> dict:
    if not (data_dir / "leads.sqlite").exists():
        return {"companies": 0, "runs": 0}
    db = connect(data_dir)
    try:
        one = lambda q: db.execute(q).fetchone()[0]
        return {"companies": one("SELECT COUNT(*) FROM companies"), "runs": one("SELECT COUNT(*) FROM runs"),
                "with_email": one("SELECT COUNT(*) FROM companies WHERE email IS NOT NULL AND email != ''"),
                "qualified": one("SELECT COUNT(*) FROM companies WHERE verdict = 'qualify'")}
    finally:
        db.close()


COLUMNS = ["company", "domain", "verdict", "score", "contact_name", "contact_title", "email", "email_source",
           "email_verified", "round", "amount", "news_headline", "news_url", "first_seen", "last_seen", "times_found"]


def rows(data_dir: Path) -> list[dict]:
    if not (data_dir / "leads.sqlite").exists():
        return []
    db = connect(data_dir)
    try:
        # a company with no website of its own is stored under "name:..."; show that as no website
        return [{**dict(r), "domain": "" if r["domain"].startswith("name:") else r["domain"]} for r in db.execute(f"SELECT {', '.join(COLUMNS)} FROM companies ORDER BY last_seen DESC, score DESC")]
    finally:
        db.close()
