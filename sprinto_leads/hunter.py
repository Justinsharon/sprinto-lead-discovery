"""Hunter.io: find the decision-maker's work email for a shortlisted company.

Auth: an `X-API-KEY` header. Either save the key as a network secret for api.hunter.io (the proxy adds
the header) or set HUNTER_API_KEY. Credits are scarce (the free plan has 25 searches a month), so the
run spends at most config.HUNTER_MAX_CALLS calls, and only on companies that passed the score.

Order of use, per company:
  1. domain-search: people Hunter knows at the domain, with position, confidence and verification.
     Their positions are mapped onto the Rubric 3 ladder in code.
  2. email-finder: only when the best person came from the company's own site and Hunter's list
     doesn't have them."""
import os

import requests

from . import config
from .contacts import pick, rung_of

API = "https://api.hunter.io/v2"


import threading
LOCK = threading.Lock()

class HunterUnavailable(RuntimeError):
    pass


class Hunter:
    def __init__(self, session: requests.Session | None = None, max_calls: int | None = None):
        self.session = session or requests.Session()
        self.key = os.environ.get("HUNTER_API_KEY", "").strip()
        self.calls, self.max_calls = 0, config.HUNTER_MAX_CALLS if max_calls is None else max_calls
        self.disabled_reason = ""

    def _get(self, path: str, params: dict) -> dict:
        if self.disabled_reason:
            raise HunterUnavailable(self.disabled_reason)
        if self.calls >= self.max_calls:
            raise HunterUnavailable(f"Hunter call budget for this run ({self.max_calls}) spent")
        headers = {"X-API-KEY": self.key or "set-by-proxy"}
        with LOCK:                 # companies are researched in parallel: the budget must hold
            if self.calls >= self.max_calls:
                raise HunterUnavailable(f"Hunter call budget for this run ({self.max_calls}) spent")
            self.calls += 1
        try:
            r = self.session.get(f"{API}/{path}", params=params, headers=headers, timeout=20)
        except requests.RequestException as e:
            raise HunterUnavailable(f"Hunter unreachable: {e.__class__.__name__}")
        if r.status_code in (401, 403):
            self.disabled_reason = "Hunter key missing or not accepted (add it for api.hunter.io)"
            raise HunterUnavailable(self.disabled_reason)
        if r.status_code == 429:
            self.disabled_reason = "Hunter rate limit or monthly credits reached"
            raise HunterUnavailable(self.disabled_reason)
        if r.status_code >= 400:
            try:
                detail = "; ".join(e.get("details", "") for e in r.json().get("errors") or [])
            except ValueError:
                detail = ""
            raise HunterUnavailable(f"Hunter error {r.status_code}" + (f": {detail}" if detail else ""))
        try:
            return r.json().get("data") or {}
        except ValueError:
            raise HunterUnavailable("Hunter returned non-JSON")

    def domain_people(self, domain: str) -> list[dict]:
        data = self._get("domain-search", {"domain": domain, "type": "personal", "limit": config.HUNTER_DOMAIN_LIMIT})
        people = []
        for e in data.get("emails") or []:
            first, last = (e.get("first_name") or "").strip(), (e.get("last_name") or "").strip()
            title = (e.get("position") or "").strip()
            if not (first and last and e.get("value")):
                continue
            r = rung_of(title)
            people.append({
                "name": f"{first} {last}", "title": title or "(no position listed)",
                "rung": r[0] if r else None, "rung_label": r[1] if r else "below the ladder",
                "source_url": f"https://hunter.io (domain search: {domain})", "quote": title,
                "hunter_email": e["value"].lower(), "hunter_confidence": e.get("confidence"),
                "hunter_status": ((e.get("verification") or {}).get("status")) or "unknown",
                "source": "hunter",
            })
        return people

    def find(self, domain: str, first: str, last: str) -> dict | None:
        data = self._get("email-finder", {"domain": domain, "first_name": first, "last_name": last})
        if not data.get("email"):
            return None
        return {"email": data["email"].lower(), "score": data.get("score"),
                "status": ((data.get("verification") or {}).get("status")) or "unknown",
                "position": data.get("position")}


def email_from_hunter(email: str, confidence, status: str, how: str) -> dict:
    conf = "high" if status == "valid" or (confidence or 0) >= 90 else "medium" if (confidence or 0) >= 70 else "low"
    return {"address": email, "confidence": conf, "method": f"Hunter.io {how} (score {confidence}, {status})",
            "alternatives": [], "verified": status == "valid"}


def enrich(lead: dict, hunter: Hunter) -> dict:
    """Merge Hunter's people with the ones found on the company's own pages, re-pick the best rung,
    and attach the best email. Returns the fields to update on the lead."""
    domain, headcount = lead["domain"], (lead.get("fields", {}).get("headcount") or {}).get("value")
    site_best = lead.get("contact")
    site_people = [p for p in [site_best] + (lead.get("alternates") or []) if p]
    try:
        hp = hunter.domain_people(domain)
    except HunterUnavailable as e:
        return {"hunter": {"used": False, "note": str(e)}}

    by_name = {p["name"].lower(): p for p in hp}
    merged = []
    for p in site_people:               # site evidence wins on title; Hunter adds the email
        h = by_name.pop(p["name"].lower(), None)
        merged.append({**p, **({k: h[k] for k in ("hunter_email", "hunter_confidence", "hunter_status")} if h else {})})
    merged += list(by_name.values())
    best, alternates, early = pick(merged, headcount)
    out = {"hunter": {"used": True, "people_found": len(hp), "calls": hunter.calls}}
    if not best:
        out.update(contact=None, alternates=[], needs_human=True)
        return out
    out.update(contact=best, alternates=alternates, early_stage_rule=early, needs_human=False)
    if best.get("hunter_email"):
        out["email"] = email_from_hunter(best["hunter_email"], best.get("hunter_confidence"),
                                         best.get("hunter_status"), "domain search")
    else:
        first, *_, last = best["name"].split()
        try:
            f = hunter.find(domain, first, last)
        except HunterUnavailable as e:
            out["hunter"]["note"] = str(e)
            f = None
        if f:
            out["email"] = email_from_hunter(f["email"], f["score"], f["status"], "email finder")
    return out
