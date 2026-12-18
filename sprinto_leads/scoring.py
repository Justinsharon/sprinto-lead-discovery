"""Rubric 2 in plain code: six signals, 100 points. A signal is 'settled' once it is earned or
every page that could earn it has been tried. The unsettled points give the loop its stopping rule:
if even the best case cannot reach 40, or the worst case already clears 70, more fetches cannot
change the decision."""
from datetime import datetime, timezone

from . import config
from .evidence_map import ROWS


def filled(fields: dict, key: str):
    v = (fields.get(key) or {}).get("value")
    if isinstance(v, (list, str)):
        return v if len(v) else None
    return v


def held_certs(fields):
    return [c for c in (filled(fields, "certifications") or []) if str(c.get("status", "")).lower() == "certified"]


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
        "cert_gap": not held_certs(fields),
        "regulated": bool(filled(fields, "regulated_buyers")),
        "cloud": bool(filled(fields, "cloud_stack")),
    }
    have_news = bool(news.get("date"))
    signals, total, unsettled = [], 0, 0
    for row in ROWS:
        if row.kind != "signal":
            continue
        got = earned[row.key]
        sources = set(row.pages) - {"news"}
        settled = got or sources <= tried or ("news" in row.pages and have_news and row.key == "growth")
        if row.key == "cert_gap":
            settled = "trust" in tried or bool(held_certs(fields))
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


def decided(s: dict) -> bool:
    """True when no remaining fetch can move the company to another band."""
    return band(s["min"]) == band(s["max"])
