"""Rubric 2 in plain code: six signals, 100 points. A signal is 'settled' once it is earned or
every page that could earn it has been tried. The unsettled points give the loop its stopping rule:
if even the best case cannot reach 40, or the worst case already clears 70, more fetches cannot
change the decision."""
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from . import config
from .evidence_map import ROWS

ORDER = {"qualify": 0, "review": 1, "drop": 2, "disqualified": 3, "unresolved": 4}
CITED_FLAG = "confirm certification: the site cites "
TRUST_HOSTS = ("safebase", "vanta", "drata", "trustcenter")
CITED_RE = re.compile(r"soc ?2|27001", re.I)


def filled(fields: dict, key: str):
    v = (fields.get(key) or {}).get("value")
    if isinstance(v, (list, str)):
        return v if len(v) else None
    return v


def held_certs(fields):
    return [c for c in (filled(fields, "certifications") or []) if str(c.get("status", "")).lower() == "certified"]


def cited_certs(fields) -> list[str]:
    """SOC 2 or ISO 27001 named on the site without saying it is held (a badge, "our SOC 2 controls").
    Not proof enough to disqualify, but no evidence of a gap either: no gap points, and a person checks."""
    return [c.get("name", "") for c in (filled(fields, "certifications") or [])
            if str(c.get("status", "")).lower() == "mentioned" and CITED_RE.search(str(c.get("name", "")))]


def months_since(date_iso: str | None) -> float | None:
    if not date_iso:
        return None
    d = datetime.fromisoformat(date_iso)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - d).days / 30.4


def score(fields: dict, tried: set, news: dict | None) -> dict:
    news = news or {}
    open_roles = filled(fields, "open_roles") or 0
    try:
        open_roles = int(open_roles)
    except (TypeError, ValueError):
        open_roles = 0
    funded_months = months_since(news.get("date"))
    certs = filled(fields, "certifications") or []
    in_progress = [c for c in certs if str(c.get("status", "")).lower() == "in_progress"]

    earned = {
        "enterprise_pressure": bool(filled(fields, "enterprise_tier") is True or filled(fields, "enterprise_customers")
                                    or filled(fields, "security_features")),
        "compliance_intent": bool(filled(fields, "compliance_roles") or in_progress),
        "growth": bool((funded_months is not None and funded_months <= config.FUNDED_RECENT_MONTHS) or open_roles >= 5),
        "cert_gap": not held_certs(fields) and not cited_certs(fields),
        "regulated": bool(filled(fields, "regulated_buyers")),
        "cloud": bool(filled(fields, "cloud_stack")),
    }
    signals, total, unsettled = [], 0, 0
    for row in ROWS:
        if row.kind != "signal":
            continue
        got = earned[row.key]
        sources = set(row.pages) - {"news"}
        settled = got or sources <= tried
        if row.key == "cert_gap":
            settled = "trust" in tried or bool(held_certs(fields) or cited_certs(fields))
        pts = row.points if got else 0
        total += pts
        if not settled and not got:
            unsettled += row.points
        signals.append({"key": row.key, "label": row.question, "max": row.points, "points": pts,
                        "earned": got, "settled": settled})
    return {"total": total, "min": total, "max": total + unsettled, "signals": signals}


def band(total: int) -> str:
    if total >= config.QUALIFY_AT:
        return "qualify"
    if total >= config.REVIEW_AT:
        return "review"
    return "drop"


def lead_key(lead: dict) -> str:
    """What makes two records the same company: the website, or the name when the website is missing or is
    a news site's (runs saved before that was fixed gave several companies inc42.com)."""
    dom = (lead.get("domain") or "").lower()
    return dom if dom and dom not in config.PUBLISHERS else "name:" + (lead.get("company") or "?").lower()


def keep_previous(report: dict, prev: dict) -> dict:
    """A new run adds to the list: its companies first (a company found again is replaced by the new
    research), then every earlier company it did not find, marked with the run it came from."""
    # a refresh that failed (site or model down) must not replace research that worked
    good = {lead_key(l) for l in prev.get("leads") or [] if l.get("verdict") != "unresolved"}
    report = {**report, "leads": [l for l in report.get("leads") or [] if l.get("verdict") != "unresolved" or lead_key(l) not in good]}
    new = {lead_key(l) for l in report["leads"]}
    old = [{**l, "carried_from": l.get("carried_from") or prev.get("generated_at")}
           for l in prev.get("leads") or [] if lead_key(l) not in new]
    before = {lead_key(l) for l in prev.get("leads") or []}
    for l in report.get("leads") or []:
        if lead_key(l) in before:
            l["found_again"] = True            # on the list already: refreshed, not new
    leads = (report.get("leads") or []) + old
    rank(leads)
    return {**report, "leads": leads, "kept_previous": len(old)}


def rank(leads: list[dict]) -> None:
    leads.sort(key=lambda l: (ORDER.get(l["verdict"], 9), -((l.get("score") or {}).get("total") or 0)))


def repair_text(x):
    """Undo UTF-8 that an earlier version read as latin-1 ("CrÃ©dit" -> "Crédit") in a saved run."""
    if isinstance(x, dict):
        return {k: repair_text(v) for k, v in x.items()}
    if isinstance(x, list):
        return [repair_text(v) for v in x]
    if isinstance(x, str) and re.search("[\u00c2-\u00f4][\u0080-\u00bf]", x):
        # each broken run of characters by itself: the rest of the text may already be right
        def fix(m):
            try:
                return m.group().encode("latin-1").decode("utf-8")
            except UnicodeError:
                return m.group()
        return re.sub("[\u00c2-\u00df][\u0080-\u00bf]|[\u00e0-\u00ef][\u0080-\u00bf]{2}|[\u00f0-\u00f4][\u0080-\u00bf]{3}", fix, x)
    return x


def size_fit(fields: dict) -> str:
    """'within' 50-200, 'near' it, 'too small', 'too large', or 'unknown'. "30+ people" is a floor, not a size, so it
    can rule a company out as too large but never as too small."""
    n, quote = filled(fields, "headcount"), str((fields.get("headcount") or {}).get("quote") or "")
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
        return "unknown"
    (lo, hi), (near_lo, near_hi) = config.ICP_EMPLOYEES, config.ICP_EMPLOYEES_NEAR
    if n > near_hi:
        return "too large"
    if n < near_lo:
        return "unknown" if re.search(rf"\b{n}\s*\+|(over|more than|at least)\s+{n}\b", quote, re.I) else "too small"
    return "within" if lo <= n <= hi else "near"


def size_gate(fields: dict) -> str | None:
    fit = size_fit(fields)
    if fit not in ("too small", "too large"):
        return None
    return f"{fit}: about {filled(fields, 'headcount'):,} employees (we sell to {config.ICP_EMPLOYEES[0]}-{config.ICP_EMPLOYEES[1]})"


def trust_center_flag(fields: dict, pages: list) -> str | None:
    """The company runs a trust center that was opened, but no certification could be read from it. A note for
    the reviewer only: it does not lower the score or hold the company back."""
    if filled(fields, "certifications"):
        return None
    for p in pages or []:
        host = urlparse(p.get("url") or "").netloc
        if p.get("type") == "trust" and p.get("ok") and (host.startswith("trust.") or any(h in host for h in TRUST_HOSTS)):
            return f"runs a trust center ({host}) but no certification could be read from it: check by hand"
    return None


def recheck_flags(lead: dict) -> None:
    """Today's flag rules on a saved lead. Hunter is one way to find an email, not a doubt about the company, so
    it is no flag. A trust center that could not be read is a note, so the score alone sets the band."""
    flags = [f for f in lead.get("flags") or [] if not f.startswith("Hunter.io not used")]
    if lead.get("verdict") in ("qualify", "review", "drop") and lead.get("score"):
        note = trust_center_flag(lead.get("fields") or {}, lead.get("pages"))
        if note and note not in flags:
            flags.append(note)
        others = [f for f in flags if "check by hand" in f and f != note or f.startswith(("B2B fit not confirmed", CITED_FLAG))]
        if note and not others and lead["verdict"] == "review":
            lead["verdict"] = band(lead["score"]["total"])
        lead["size_fit"] = size_fit(lead.get("fields") or {})
        size = size_gate(lead.get("fields") or {})
        if size:
            lead["verdict"], lead["short_circuit"] = "disqualified", size
    if "flags" in lead or flags:
        lead["flags"] = flags


def recheck_certs(leads: list[dict]) -> None:
    """Apply the cited-certification rule to a run saved before it existed: take back the gap points,
    re-band, flag and re-rank. Works on the loaded copy; nothing is fetched or written."""
    for l in leads:
        recheck_flags(l)
        cited = cited_certs(l.get("fields") or {})
        if not cited or l.get("verdict") not in ("qualify", "review", "drop") or not l.get("score"):
            continue
        flag = CITED_FLAG + ", ".join(cited)
        if flag not in l.setdefault("flags", []):
            l["flags"].append(flag)
        s = l["score"]
        gap = next((x for x in s["signals"] if x["key"] == "cert_gap"), None)
        if not gap or not gap["earned"]:
            continue
        for k in ("total", "min", "max"):
            s[k] -= gap["points"]
        gap.update(points=0, earned=False, settled=True)
        new = band(s["total"])
        if ORDER[new] > ORDER[l["verdict"]]:      # a lead already held back for another reason is not promoted
            l["verdict"] = new
    rank(leads)


def decided(s: dict) -> bool:
    """True when no remaining fetch can move the company to another band."""
    return band(s["min"]) == band(s["max"])
