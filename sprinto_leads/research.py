"""The scraping loop. Read the homepage, check in code which evidence-map fields are filled, and
fetch the next rung only for what is still missing, until the decision is settled or the budget
(4 fetches beyond the homepage) runs out. At the cap the company goes to a human, not to 'try harder'."""
import json
import re
from urllib.parse import urlparse

from . import ats, config
from .clean import clean_html, same_site
from .evidence_map import PAGES, RUNGS
from .extract import extract_fields
from .llm import LLMError
from .scoring import CITED_FLAG, band, cited_certs, decided, filled, held_certs, score, size_fit, size_gate, trust_center_flag

EMAIL_RX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def find_page_url(page_type: str, links: list, domain: str, guesses: int = 1) -> list[str]:
    """Prefer links the site itself shows. Only when it shows none, guess the usual paths, and only
    as many as the question's fetch limit allows: a guessed 404 still costs a fetch."""
    words = PAGES[page_type]["words"]
    picks = []
    for url, text in links:
        hay = (url.lower().rstrip("/").rsplit("/", 1)[-1] + " " + text.lower())
        if any(w in hay for w in words):
            third_party_trust = page_type == "trust" and any(
                h in urlparse(url).netloc for h in ("safebase", "trust.", "vanta", "drata", "trustcenter"))
            ats_board = page_type == "careers" and ats.board_api(url)
            if same_site(url, domain) or third_party_trust or ats_board:
                picks.append(url)
    if not picks:
        picks = [f"https://{domain}{p}" for p in PAGES[page_type]["paths"][:guesses]]
    return list(dict.fromkeys(picks))


def merge(fields: dict, new: dict):
    for k, v in new.items():
        if k not in fields or k == "certifications":
            if k == "certifications" and k in fields:
                names = {c.get("name") for c in fields[k]["value"]}
                fields[k]["value"] += [c for c in v["value"] if c.get("name") not in names]
            else:
                fields[k] = v


def needed(page_type: str, fields: dict) -> list[str]:
    want = [f for f in PAGES[page_type]["fields"] if f not in fields]
    return want


def research(company: dict, fetcher, llm) -> dict:
    domain = company["domain"]
    news = company.get("news") or {}
    fields, rejected, tried, pages, flags = {}, [], set(), [], []
    emails: set = set()

    if news.get("round"):
        fields["funding_stage"] = {"value": news["round"].title(), "quote": news.get("headline", ""),
                                   "url": news.get("url"), "page": "news"}

    # --- homepage (free) -------------------------------------------------------
    home = None
    for url in (f"https://{domain}/", f"https://www.{domain}/"):
        page = fetcher.get(url)
        pages.append({"type": "home", "url": url, "ok": page.ok, "reason": page.reason, "counted": False})
        if page.ok:
            emails.update(EMAIL_RX.findall(page.html))
            home = clean_html(page.html, page.final_url or url)
            if home.js_shell:
                pages[-1].update(ok=False, reason="js_rendered")
                flags.append("homepage needs JavaScript; facts may be missing")
            break
    if home is None:
        return finish(company, fields, rejected, pages, flags, tried, "unresolved",
                      short="homepage unreachable: " + pages[-1]["reason"], emails=emails)

    try:
        got, rej = extract_fields(llm, "home", domain, home, needed("home", fields), company["company"])
    except LLMError as e:
        flags.append(f"model failed on the homepage: {e}")
        return finish(company, fields, rejected, pages, flags, tried, "unresolved",
                      short="model unavailable while reading the homepage", emails=emails)
    merge(fields, got); rejected += rej
    tried.add("home")
    links = home.links

    gate = gates(fields)
    if gate:
        return finish(company, fields, rejected, pages, flags, tried, "disqualified", short=gate, emails=emails)

    # --- the loop ------------------------------------------------------------
    fetches = 0
    while fetches < config.MAX_RESEARCH_FETCHES:
        s = score(fields, tried, news)
        if decided(s) and "sells_to_business" in fields:
            break
        nxt = next_rung(fields, tried)
        if not nxt:
            break
        tried.add(nxt)
        budget = config.MAX_RESEARCH_FETCHES - fetches
        got = fetch_rung(nxt, links, domain, fetcher, llm, company["company"], fields, rejected, pages, budget, emails)
        fetches = sum(1 for p in pages if p["counted"])
        merge(fields, got)
        gate = gates(fields)
        if gate:
            return finish(company, fields, rejected, pages, flags, tried, "disqualified", short=gate, fetches=fetches, emails=emails)

    if fetches >= config.MAX_RESEARCH_FETCHES and not decided(score(fields, tried, news)):
        flags.append(f"fetch cap ({config.MAX_RESEARCH_FETCHES}) reached before the score settled")
    return finish(company, fields, rejected, pages, flags, tried, None, fetches=fetches, emails=emails)


def next_rung(fields: dict, tried: set) -> str | None:
    for rung in RUNGS:
        if rung in tried:
            continue
        if rung == "product" and "sells_to_business" in fields:
            continue
        if rung == "trust" and held_certs(fields):
            continue
        if needed(rung, fields):
            return rung
    return None


def fetch_rung(rung, links, domain, fetcher, llm, name, fields, rejected, pages, budget, emails) -> dict:
    """Every HTTP request beyond the homepage counts against the budget, including a 404 on a
    guessed path. A rung gets at most two tries: the site's own link, then the usual path."""
    used = 0
    for url in find_page_url(rung, links, domain, guesses=2 if rung == "careers" else 1)[:2]:
        if used >= budget:
            break
        board = ats.board_api(url) if rung == "careers" else None
        if board:
            return read_board(board, url, fetcher, pages)
        page = fetcher.get(url)
        used += 1
        emails.update(EMAIL_RX.findall(page.html or ""))
        pages.append({"type": rung, "url": url, "ok": page.ok, "reason": page.reason, "counted": True})
        if not page.ok:
            if page.status == 404:
                continue
            return {}
        clean = clean_html(page.html, page.final_url or url)
        if clean.js_shell:
            pages[-1].update(ok=False, reason="js_rendered")
            return {}
        if rung == "careers" and used < budget:   # careers page that links out to a job board
            for link, _ in clean.links:
                b = ats.board_api(link)
                if b:
                    got = read_board(b, link, fetcher, pages)
                    if got:
                        return got
                    break
        try:
            got, rej = extract_fields(llm, rung, url, clean, needed(rung, fields), name)
        except LLMError as e:
            pages[-1].update(ok=False, reason=f"model_error: {str(e)[:80]}")
            return {}
        rejected += rej
        return got
    return {}


def read_board(board, link, fetcher, pages) -> dict:
    kind, api = board
    page = fetcher.get(api)
    pages.append({"type": "careers", "url": api, "ok": page.ok, "reason": page.reason, "counted": True})
    if not page.ok:
        return {}
    try:
        return ats.fields_from_jobs(ats.parse_board(kind, json.loads(page.html)), link)
    except ValueError:
        return {}


def gates(fields: dict) -> str | None:
    held = held_certs(fields)
    if held:
        return "already certified: " + ", ".join(c.get("name", "?") for c in held)
    if (fields.get("sells_to_business") or {}).get("value") is False:
        return "not B2B software: " + str(filled(fields, "buyer") or "consumer or non-software")
    return size_gate(fields)


def finish(company, fields, rejected, pages, flags, tried, verdict, short=None, fetches=0, emails=()):
    news = company.get("news") or {}
    s = score(fields, tried, news)
    if verdict is None:
        verdict = band(s["total"])
        if "sells_to_business" not in fields:
            flags.append("B2B fit not confirmed on site: manual review")
            if verdict == "qualify":
                verdict = "review"
        if "trust" in tried and not any(p["type"] == "trust" and p["ok"] for p in pages):
            flags.append("no trust/security page found: treated as not certified")
        note = trust_center_flag(fields, pages)
        if note:
            flags.append(note)
        if cited_certs(fields):
            flags.append(CITED_FLAG + ", ".join(cited_certs(fields)))
        stage_known = "funding_stage" in fields or (filled(fields, "open_roles") or 0) >= 5 or \
            filled(fields, "enterprise_tier") is True
        if not stage_known:
            flags.append("stage not confirmed: ranked lower")
    return {**company, "fields": fields, "rejected": rejected, "pages": pages, "flags": flags,
            "fetches_used": fetches, "score": s, "size_fit": size_fit(fields), "verdict": verdict, "short_circuit": short,
            "site_emails": sorted({e.lower() for e in emails if e.lower().endswith("@" + company["domain"])})}
