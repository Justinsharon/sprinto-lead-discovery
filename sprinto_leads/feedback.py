"""The feedback loop: Signal -> Capture -> Store -> Retrieve -> Apply.

Signal:   approve as-is, edit and approve, or reject.
Capture:  the exact before/after text, the action, the reason and the disagreement score.
Store:    review records (before/after pairs) and the lessons drawn from them: Postgres (Supabase or Neon)
          when DATABASE_URL is set, else data/feedback.json.
Retrieve: the strongest lessons and the most relevant before/after examples.
Apply:    drafts.write_draft puts them in their own prompt section.

Disagreement (Knowledge Base, section 5): unchanged approval = 0; edited = share of words changed x 100
(normalised word-level edit distance); rejection = 100."""
import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import config

LOCK = threading.RLock()


def words(text: str) -> list[str]:
    return re.findall(r"\w+|[^\w\s]", (text or "").lower())


def edit_distance(a: list, b: list) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def disagreement(action: str, before: dict, after: dict | None) -> float:
    if action == "reject":
        return 100.0
    if action == "approve" or not after:
        return 0.0
    a = words(before.get("subject", "") + " \n " + before.get("body", ""))
    b = words(after.get("subject", "") + " \n " + after.get("body", ""))
    if not a and not b:
        return 0.0
    return round(100 * edit_distance(a, b) / max(len(a), len(b)), 1)


class Store:
    """In memory while running; saved to Postgres (Supabase / Neon) when DATABASE_URL is set, else to a file."""

    def __init__(self, path: Path, database_url: str | None = None):
        self.path = path
        url = config.DATABASE_URL if database_url is None else database_url
        self.db = None
        if url:
            from .pgstore import PgBackend, import_file
            self.db = PgBackend(url)
            self.data = self.db.load() or import_file(self.db, path) or {"version": 0, "records": [], "lessons": []}
            return
        self.data = json.loads(path.read_text()) if path.exists() else {"version": 0, "records": [], "lessons": []}

    @property
    def where(self) -> str:
        return "postgres" if self.db else "file"

    def save(self):
        if self.db:
            with LOCK:
                self.db.save(self.data)
            return
        with LOCK:   # the review thread and the learning worker both save; they share one temp file
            tmp = self.path.with_suffix(".tmp")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self.data, indent=1))
            tmp.replace(self.path)

    @property
    def version(self) -> int:
        return self.data["version"]

    def add_record(self, rec: dict) -> dict:
        rec = {"id": uuid.uuid4().hex[:10], "at": datetime.now(timezone.utc).isoformat(), **rec}
        self.data["records"].append(rec)
        self.save()
        return rec

    # --- retrieve ---------------------------------------------------------------
    def top_lessons(self) -> list[dict]:
        ls = sorted(self.data["lessons"], key=lambda l: (l["support"], l["updated"]), reverse=True)
        return ls[: config.LESSONS_IN_PROMPT]

    def examples_for(self, lead: dict) -> list[dict]:
        """Before/after pairs from edited reviews; same ladder rung first, then most recent."""
        rung = (lead.get("contact") or {}).get("rung")
        edited = [r for r in self.data["records"] if r["action"] == "edit"]
        edited.sort(key=lambda r: (r.get("rung") == rung, r["at"]), reverse=True)
        return edited[: config.EXAMPLES_IN_PROMPT]

    # --- learn ------------------------------------------------------------------
    def learn(self, rec: dict, llm) -> list[dict]:
        """Turn one review into general lessons, or reinforce ones already known."""
        if rec["action"] == "approve":
            for lid in rec.get("lessons_applied", []):   # an untouched draft confirms the lessons it used
                for l in self.data["lessons"]:
                    if l["id"] == lid:
                        l["support"] += 1
            self.save()
            return []
        known = [{"id": l["id"], "rule": l["rule"]} for l in self.data["lessons"]]
        if rec["action"] == "reject":
            change = f"She REJECTED this draft. Reason: {rec.get('reason') or '(none given)'}\nDRAFT:\n{rec['before']['body']}"
        else:
            change = (f"BEFORE (AI draft):\nSubject: {rec['before']['subject']}\n{rec['before']['body']}\n\n"
                      f"AFTER (what she approved):\nSubject: {rec['after']['subject']}\n{rec['after']['body']}"
                      + (f"\n\nHer note: {rec['reason']}" if rec.get("reason") else ""))
        prompt = (
            "The Growth Lead reviewed an outbound email draft. Work out what she consistently wants, as "
            "short general rules that would improve FUTURE drafts to OTHER companies (not facts about this "
            "company). Ignore pure typo fixes.\n\n" + change +
            f"\n\nLessons already known: {json.dumps(known)}\n\n"
            'Return {"new": [{"rule": "imperative, under 20 words", "part": "subject|opening|body|pitch|ask|tone"}], '
            '"reinforced": ["<id of a known lesson this edit confirms>"]}. At most 3 new rules; none that repeat a known one.'
        )
        res = llm.json(prompt, "You turn editor feedback into reusable writing rules. Reply with JSON only.",
                       model=config.MODEL_SMART, max_tokens=700)
        now = datetime.now(timezone.utc).isoformat()
        added = []
        with LOCK:
            for lid in res.get("reinforced") or []:
                for l in self.data["lessons"]:
                    if l["id"] == lid:
                        l["support"] += 1
                        l["updated"] = now
                        l["from"].append(rec["id"])
            for n in (res.get("new") or [])[:3]:
                rule = str(n.get("rule") or "").strip()
                if not rule:
                    continue
                l = {"id": uuid.uuid4().hex[:8], "rule": rule, "part": n.get("part") or "body", "support": 1,
                     "created": now, "updated": now, "from": [rec["id"]]}
                self.data["lessons"].append(l)
                added.append(l)
            self.data["lessons"].sort(key=lambda l: (l["support"], l["updated"]), reverse=True)
            self.data["lessons"] = self.data["lessons"][: config.MAX_LESSONS]
            self.data["version"] += 1
            rec["lessons_added"] = [l["id"] for l in added]
            self.save()
        return added


def series(records: list[dict]) -> list[dict]:
    """One point per review, in order: the chart data."""
    pts, lessons = [], set()
    for i, r in enumerate(sorted(records, key=lambda r: r["at"]), 1):
        lessons |= set(r.get("lessons_added") or [])
        pts.append({"n": i, "company": r["company"], "action": r["action"], "disagreement": r["disagreement"],
                    "personalization": r.get("personalization_before"), "lessons_total": len(lessons),
                    "lessons_used": len(r.get("lessons_applied") or []), "at": r["at"]})
    return pts
