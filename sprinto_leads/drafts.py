"""Act: write a first email the Growth Lead would put her name on, from verified facts only.
Fixed rules come first; lessons learned from her edits go in a separate section and never
override them. Nothing is ever sent from here: drafts wait for her review."""
import re
from datetime import datetime, timezone

from . import config
from .clean import ascii_fold

FIXED_RULES = """Fixed rules (never break these):
1. Open with one specific, verifiable fact about this company from the FACTS list. No generic praise, no "I hope this finds you well".
2. Connect that fact to a compliance consequence (enterprise security reviews, SOC 2 / ISO 27001 / GDPR readiness) before naming Sprinto.
3. Mention Sprinto once, in one sentence: Sprinto automates compliance certification (SOC 2, ISO 27001, GDPR) for SaaS companies.
4. End with one short ask (under 15 words) for a 30-minute intro call. No calendar links.
5. 70-120 words in the body. Plain text. No bullet points, no exclamation marks.
6. Use only facts from the FACTS list. Never invent customers, numbers, deadlines or claims about Sprinto.
   Never guess what their team is doing, thinking or struggling with ("your team is probably working out..."),
   or what a fact shows about their priorities ("so compliance is clearly on your radar"). Say what their kind of buyer
   usually asks for instead, and name that buyer ("banks usually ask for...").
7. Address the person by first name."""

SYSTEM = ("You write first-touch B2B emails for Sprinto's Growth Lead. They will be reviewed and edited by "
          "her before anything is sent. Reply with JSON only.")


def facts_for(lead: dict) -> list[dict]:
    """The verified, quotable facts a draft may use."""
    out = []
    n = lead.get("news") or {}
    if n.get("headline"):
        out.append({"key": "funding", "fact": f"{n['headline']} ({(n.get('date') or '')[:10]})",
                    "terms": [t for t in (n.get("amount"), (n.get("round") or "").title(), "raised", "funding") if t]})
    for key, f in (lead.get("fields") or {}).items():
        if key in ("sells_to_business", "funding_stage", "headcount"):
            continue
        v = f.get("value")
        if v in (None, False, [], ""):
            continue
        if key == "certifications":
            terms = [c["name"] for c in v if isinstance(c, dict)]
            text = ", ".join(f"{c['name']} ({c['status'].replace('_', ' ')})" for c in v if isinstance(c, dict))
        elif isinstance(v, list):
            terms, text = [str(x) for x in v], ", ".join(map(str, v))
        elif v is True:
            terms, text = [{"enterprise_tier": "enterprise"}.get(key, key.replace("_", " "))], f'"{f.get("quote")}"'
        else:
            terms, text = [str(v)], str(v)
        out.append({"key": key, "fact": f"{key.replace('_', ' ')}: {text} (source quote: \"{f.get('quote', '')[:140]}\")",
                    "terms": terms})
    return out


def personalization(body: str, facts: list[dict]) -> dict:
    """Share of the target number of verified company facts that the email actually uses.
    A fact counts when one of its terms appears in the email as a whole word or phrase."""
    hay = " " + re.sub(r"[^a-z0-9]+", " ", ascii_fold(body).lower()) + " "
    used = []
    for f in facts:
        for t in f["terms"]:
            tt = " " + re.sub(r"[^a-z0-9]+", " ", ascii_fold(str(t)).lower()).strip() + " "
            if len(tt.strip()) >= 2 and tt in hay:
                used.append(f["key"])
                break
    score = min(100, round(100 * len(used) / config.PERSONAL_FACTS_TARGET))
    return {"score": score, "facts_used": used}


def lessons_block(lessons: list[dict], examples: list[dict]) -> str:
    if not lessons and not examples:
        return ""
    lines = ["Learned from the Growth Lead's past edits (apply them; the fixed rules above still win):"]
    lines += [f"- {l['rule']}" for l in lessons]
    for ex in examples:
        lines.append(f"\nExample of her edit ({ex['company']}):\nBEFORE:\n{ex['before']['body'][:700]}\n"
                     f"AFTER (what she approved):\n{ex['after']['body'][:700]}")
    return "\n".join(lines)


# a guess about the inside of their company, which no fact on the list can support
GUESS = re.compile(r"\b(?:you|your (?:\w+ ){0,2}(?:team|teams|company|people|engineers))(?:'re|\u2019re| is| are| have| has|'ve|\u2019ve)? "
                   r"(?:probably|likely|surely|no doubt|undoubtedly|presumably|must be)\b"
                   r"|\b(?:probably|likely|presumably|no doubt|i imagine|i(?:'m| am) sure|i(?:'d| would) guess) (?:that )?(?:you|your team)\b"
                   r"|\bon (?:the|your) radar\b|\btop of mind\b|\b(?:clearly|obviously|evidently) (?:a |your |an? \w+ )?priority\b"
                   r"|\b(?:you(?:'re|\u2019re| are)|your (?:\w+ )?team is) already (?:thinking|feeling|fielding|preparing|dealing|working (?:out|through|on))\b", re.I)


def write_draft(lead: dict, llm, lessons: list[dict], examples: list[dict], lessons_version: int) -> dict:
    c = lead.get("contact") or {}
    facts = facts_for(lead)
    prompt = (
        f"{FIXED_RULES}\n\n{lessons_block(lessons, examples)}\n\n"
        f"COMPANY: {lead['company']} ({lead.get('domain')})\n"
        f"RECIPIENT: {c.get('name')}, {c.get('title')}\n"
        f"WHY THEY FIT: ICP score {(lead.get('score') or {}).get('total')}/100\n"
        "FACTS (the only facts you may use):\n" + "\n".join(f"- {f['fact']}" for f in facts) +
        ("\nUse at least two of these facts, keeping their names and key words as written." if len(facts) > 1 else "") +
        '\n\nReturn {"subject": "...", "body": "..."}. Sign off as "Growth Lead, Sprinto" with no name.'
    )
    res = llm.json(prompt, SYSTEM, model=config.MODEL_SMART, max_tokens=900)
    subject, body = str(res.get("subject") or "").strip(), str(res.get("body") or "").strip()
    if not body:
        raise ValueError("model returned an empty draft")
    # checked in code: the email names its company, guesses nothing about their team, and uses two facts when two are known. One rewrite, kept only if better.
    need = min(2, len(facts))
    meets = lambda sub, txt: (lead["company"].lower() in txt.lower(), not GUESS.search(txt), min(need, len(personalization(sub + " " + txt, facts)["facts_used"])))
    if meets(subject, body) < (True, True, need):
        again = llm.json(prompt + f"\n\nYour last version was too general, or guessed what their team is doing. Make no such guess. The body must name {lead['company']} and use at least "
                         f"{need} different facts from the list, keeping their names and key words as written.",
                         SYSTEM, model=config.MODEL_SMART, max_tokens=900)
        sub2, body2 = str(again.get("subject") or subject).strip(), str(again.get("body") or "").strip()
        if body2 and meets(sub2, body2) > meets(subject, body):
            subject, body = sub2, body2
    if lead["company"].lower() not in subject.lower():
        subject = f"{lead['company']}: {subject}" if subject else lead["company"]
    p = personalization(subject + " " + body, facts)
    return {"subject": subject, "body": body, "personalization": p["score"], "facts_used": p["facts_used"],
            "lessons_version": lessons_version, "lessons_applied": [l["id"] for l in lessons],
            "created": datetime.now(timezone.utc).isoformat(), "model": config.MODEL_SMART}
