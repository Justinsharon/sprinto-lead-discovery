"""Look up the contact's work email in Hunter.io for leads already on the list, without researching them again.
At most 2 Hunter searches a lead. The contact stays the same unless Hunter only has a verified address for someone
else on the decision-maker ladder; then the first email is written again for that person."""
import json
import os
from pathlib import Path

from .hunter import Hunter, HunterUnavailable, email_from_hunter, enrich
from .review import DraftBook, draft_pending
from .feedback import Store


def wanted(leads: list[dict], drafts: dict, domains: list[str]) -> list[dict]:
    """Named leads, else every qualified one with no verified address. Never one already emailed."""
    ok = [l for l in leads if l.get("domain") and l.get("contact") and (drafts.get(l["domain"]) or {}).get("status") != "sent"]
    if domains:
        return [l for l in ok if l["domain"] in domains]
    return [l for l in ok if l.get("verdict") == "qualify" and not (l.get("email") or {}).get("verified")]


def look_up(lead: dict, hunter: Hunter) -> str:
    """Update the lead; returns 'same', 'changed' (another contact) or the reason nothing was found."""
    was = lead["contact"]
    got = enrich(lead, hunter)
    if not got["hunter"].get("used"):
        return got["hunter"]["note"]
    now, email = got.get("contact") or {}, got.get("email") or {}
    if now.get("name", "").lower() != was["name"].lower():
        try:                                       # prefer the person the email was written to
            first, *_, last = was["name"].split()
            f = hunter.find(lead["domain"], first, last)
        except (HunterUnavailable, ValueError):
            f = None
        if f and (f["status"] == "valid" or not email.get("verified")):
            lead["email"] = email_from_hunter(f["email"], f["score"], f["status"], "email finder")
            return "same"
        if not email.get("verified"):
            return "Hunter has no address for this contact"
        lead.update({k: got[k] for k in ("contact", "alternates", "early_stage_rule") if k in got}, email=email)
        return "changed"
    if not email:
        return "Hunter has no address for this contact"
    lead["email"] = email
    return "same"


def main(data_dir: Path, domains: list[str], llm=None, hunter: Hunter | None = None, log=print) -> int:
    path, hunter = data_dir / "leads.json", hunter or Hunter()
    run, book = json.loads(path.read_text()), DraftBook(data_dir / "drafts.json")
    todo, done = wanted(run["leads"], book.data, domains), 0
    log(f"{len(todo)} leads to look up, at most {2 * len(todo)} Hunter searches")
    for lead in todo:
        out = look_up(lead, hunter)
        if out == "changed":                       # written to someone else: back to a new draft, reviewed again
            d = book.data.setdefault(lead["domain"], {"versions": [], "status": "pending"})
            for k in ("final", "review_id", "to"):
                d.pop(k, None)
            d["status"] = "pending"
            book.save()
        done += out in ("same", "changed")
        e = lead.get("email") or {}
        log(f"{lead['company']}: " + (f"{lead['contact']['name']} <{e['address']}> {'verified' if e.get('verified') else e.get('confidence', '') + ' confidence'}"
            + (" (new contact, writing a new email)" if out == "changed" else "") if out in ("same", "changed") else out))
        if out == "changed":
            if llm is None:
                from .llm import LLM
                llm = LLM()
            draft_pending(run["leads"], book, Store(data_dir / "feedback.json"), llm, log, only=lead["domain"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(run, indent=1, default=str))
    os.replace(tmp, path)                          # last: a running dashboard reloads when leads.json changes
    log(f"{done} of {len(todo)} found with {hunter.calls} Hunter searches")
    return done
