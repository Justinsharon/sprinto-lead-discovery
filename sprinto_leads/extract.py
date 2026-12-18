"""The AI box: read one cleaned page and fill named fields, each with a verbatim quote.
Code then checks every quote against the page and drops any field whose quote is not there."""
import json
import re

from . import config
from .clean import Clean, quote_in
from .evidence_map import FIELDS

SYSTEM = (
    "You extract facts from a company's public web page for B2B sales research. "
    "Only report what the page itself says. For every field you fill, copy a short verbatim quote "
    "(under 160 characters) from the page that proves it. If the page does not say it, use null. "
    "Never guess. Reply with JSON only."
)


def extract_fields(llm, page_type: str, url: str, page: Clean, wanted: list[str], company: str) -> tuple[dict, list]:
    spec = {k: FIELDS[k] for k in wanted}
    body = f"TITLE: {page.title}\nMAIN TEXT: {page.text[:config.PAGE_TEXT_CHARS]}\nFOOTER: {page.footer[:3000]}"
    prompt = (
        f"Company: {company}\nPage type: {page_type}\nURL: {url}\n\n"
        f"Fields to fill (key: meaning):\n{json.dumps(spec, indent=1)}\n\n"
        'Return {"<field>": {"value": <value or null>, "quote": "<verbatim text from the page>"}} for every field.\n\n'
        f"PAGE:\n{body}"
    )
    raw = llm.json(prompt, SYSTEM, model=config.MODEL_SMART, max_tokens=1800)
    return validate(raw if isinstance(raw, dict) else {}, wanted, page, url, page_type)


def validate(raw: dict, wanted: list, page: Clean, url: str, page_type: str) -> tuple[dict, list]:
    kept, rejected = {}, []
    for key in wanted:
        item = raw.get(key)
        if not isinstance(item, dict):
            continue
        value, quote = item.get("value"), str(item.get("quote") or "")
        if value in (None, "", [], False) and key not in ("sells_to_business", "enterprise_tier"):
            continue
        if value is None:
            continue
        if not quote_in(quote, page.title, page.text, page.footer):
            rejected.append({"field": key, "value": value, "quote": quote, "url": url, "why": "quote not on page"})
            continue
        if key in ("open_roles", "headcount"):
            value = to_int(value)
            if value is None:
                continue
        kept[key] = {"value": value, "quote": quote, "url": url, "page": page_type}
    return kept, rejected


def to_int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    m = re.search(r"\d[\d,]*", str(v))
    return int(m.group().replace(",", "")) if m else None
