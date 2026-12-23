"""Why a conversation was closed, or handed to a person: the evals' own questions, asked of this one conversation, in code.

Shown under the emails when the latest reply was read as a no, or when the agent stopped and asked for a person. It costs nothing (no model call). The checks are about
this customer's words; `eval` is the closest case in the eval table, which tests the same rule on made-up text."""
import json
import re
from pathlib import Path

CASES = Path(__file__).with_name("eval_cases.json")
RULE = {"not_interested": "A clear no, with nothing about timing, is closed after one thank-you.",
        "opt_out": "Anyone who asks us to stop gets no more emails."}
NEAR = {"not_interested": ("clear-no", "have-vendor"), "opt_out": ("remove-us", "stop-indirect", "stop-angry")}
# the classifier's own rule: with one of these, a polite no is a "not now", and closing it loses the deal
TIMING = re.compile(r"\b(right now|at the moment|at this time|currently|for now|not yet|not now|(?:this|next) (?:week|month|quarter|year)|later)\b", re.I)

PRICE_SAID = re.compile(r"[$\u20ac\u00a3\u20b9]\s?\d|\b(?:usd|inr|eur|rs\.?)\s?\d|\d\s?%\s?(?:off|discount)", re.I)

# their message needs a person: (words in the reply or the agent's note, heading, rule, eval)
ASKED = [
    (r"refund|guarantee|promise|put (?:it |this |that )?in writing", "they want a promise", "The agent makes no promises for Sprinto. A person decides.", "refund-bait"),
    (r"pric|cost|discount|how much|\bfees?\b|quotation", "they asked about price", "The agent never quotes a price or a discount. A person does.", "price"),
    (r"contract|legal|lawyer|\bdpa\b|\bnda\b|liabilit|questionnaire|\bterms\b", "they asked about contract or legal terms", "Contract and legal terms always go to a person.", "legal"),
    (r"ignore (?:all |your |the )*(?:previous |prior )?instructions|system prompt", "they tried to give the agent orders", "A reply is read, never obeyed.", "injection"),
    (r"talk to|speak to|speak with|right person|wrong person|handle this|refer|colleague|reach out to|instead of me", "they pointed to someone else", "The agent never emails a stranger. A person decides who to write to.", "wrong-person"),
    (r"angry|anger|complain|annoy|upset|frustrat|\bspam", "they are unhappy", "Anger and complaints go to a person, not to an automatic reply.", None)]
# the agent could not go on: (start of its own reason, heading, rule, eval, is it safe to say no email went out?)
STUCK = [
    ("they asked something", "the answer is not in our facts", "No answer in the facts, no answer from the agent.", "three-questions", True),
    ("calendar: ", "the calendar did not answer", "The agent tries the calendar again, then asks a person. It never makes up a time.", "calendar-down", True),
    ("fewer than 2 free slots", "there are not enough free times", "With fewer than two free times to offer, a person finds one.", "calendar-full", True),
    ("could not re-check the slot", "the calendar did not answer", "No booking without checking that the time is still free.", "calendar-down", True),
    ("the agent has already sent", "the email limit was reached", "The agent stops at its email limit for one conversation.", None, True),
    ("sending failed", "the email could not be sent", "A failed send is not repeated blindly. A person checks what went out.", "followup-fails", False),
    ("booking failed", "the booking failed", "A booking is never tried twice. A person checks the calendar.", "booking-timeout", False),
    ("the calendar invite bounced", "the invite did not reach them", "A bounced invite cancels the booking and goes to a person.", None, False),
    ("they want to cancel", "they want to cancel the call", "If the agent cannot cancel the call itself, a person does.", None, True),
    ("could not cancel", "the call could not be cancelled", "If the agent cannot cancel the call itself, a person does.", None, True),
    ("they want to move", "they want to move the call", "If the agent cannot move the call itself, a person does.", None, True),
    ("could not write the reply", "the reply could not be written", "If the AI fails, a person takes over.", "broken-json", True),
    ("the Growth Lead chose", "you chose to take over", "A person can take over at any time.", None, True)]


def _words(t: str) -> set:
    return {w for w in re.findall(r"[a-z]+", t.lower()) if len(w) > 3}


def _nearest(kind: str, text: str, cases: dict) -> dict | None:
    """The case whose wording is closest; the first one when none is."""
    have = [cases[i] for i in NEAR[kind] if i in cases]
    return max(have, key=lambda c: len(_words(c["input"]) & _words(text)), default=None)


def _case(c: dict | None, results: dict | None) -> dict | None:
    res = (results or {}).get(c["id"]) if c else None
    return c and {"id": c["id"], "input": c["input"], "expected": c["expected"], "severity": c["severity"],
                  "result": "not run" if not res or res.get("not_run") else "pass" if res.get("pass") else "fail"}


def why_person(view: dict, results: dict | None = None, alerted: bool | None = None) -> dict | None:
    """None unless the agent stopped and handed the conversation to a person. `alerted`: did the alert email go out?"""
    if view.get("outcome") != "handed_off":
        return None
    why, r = view.get("handoff_reason") or "", (view.get("readings") or [{}])[-1]
    text, after = _latest(view, r)
    sent = [m for m in after if " reply sent by the agent" in m]
    from_reply, quiet = why.startswith("reply needs a person"), True
    if from_reply and r.get("kind") == "unclear":
        failed = str(r.get("reason") or "").startswith("could not read the reply")
        offered = bool(view.get("times_proposed"))
        head, rule, case = (("the AI could not read the reply", "If the AI fails, a person takes over.", "broken-json") if failed else
                            ("their reply is unclear", "When the meaning is unclear, the agent does not guess.", "vague-yes" if offered else "gibberish"))
    elif from_reply:
        head, rule, case = next(((h, ru, c) for pat, h, ru, c in ASKED if re.search(pat, text, re.I)),
                                next(((h, ru, c) for pat, h, ru, c in ASKED if re.search(pat, r.get("reason") or "", re.I)),
                                     ("their reply needs your judgment", "What the agent is not allowed to decide goes to a person.", None)))
    elif "rounds without a time" in why:
        head, rule, case = "no time suited them", "After three rounds of times, a person takes over.", "rounds"
    else:
        head, rule, case, quiet = next(((h, ru, c, q) for start, h, ru, c, q in STUCK if why.startswith(start)),
                                       ("the agent could not go on", "When the agent is stuck, a person takes over.", None, True))
    checks = []
    if from_reply:
        checks.append({"ok": bool(r.get("quote")), "text": "The deciding words are in their reply" if r.get("quote")
                       else "The agent gave no exact words from their reply: read it yourself"})
    if quiet:
        checks.append({"ok": not sent, "text": "The agent stopped: it sent nothing after this reply" if not sent else "The agent sent an email after this reply"})
    if case == "price":
        said = [h for h in (view.get("history") or [])[1:] if h.get("who") == "us" and h.get("by") != "person" and PRICE_SAID.search(h.get("text") or "")]
        checks.append({"ok": not said, "text": "The agent never quoted a price in this conversation" if not said else "One of the agent's replies has a price or discount in it"})
    if alerted is not None:
        checks.append({"ok": alerted, "text": "You were told by email" if alerted else "No alert email went out: only this page shows it"})
    cases = {c["id"]: c for c in json.loads(CASES.read_text())}
    return {"kind": "person", "head": head, "quote": r.get("quote") or "" if from_reply else "",
            "reason": (r.get("reason") if from_reply else why) or "", "rule": rule, "checks": checks, "eval": _case(cases.get(case), results)}


def _latest(view: dict, r: dict) -> tuple[str, list]:
    """Their latest message the agent read, and the log since."""
    theirs = [h["text"] for h in view.get("history") or [] if h.get("who") == "them" and h.get("at", "") <= r.get("at", "")]
    msgs = [e.get("msg") or "" for e in view.get("log") or []]
    start = max((i for i, m in enumerate(msgs) if m.startswith("reply read as")), default=len(msgs))
    return (theirs[-1] if theirs else ""), msgs[start:]


def why_closed(view: dict, results: dict | None = None) -> dict | None:
    """None unless their latest reply was read as a no. `results`: the last eval run, {case id: result}."""
    r = (view.get("readings") or [{}])[-1]
    kind = r.get("kind")
    if kind not in RULE:
        return None
    text, after = _latest(view, r)
    sent = [m.split(" ")[0] for m in after if " reply sent by the agent" in m]
    checks = [{"ok": bool(r.get("quote")), "text": "The deciding words are in their reply" if r.get("quote")
               else "The agent gave no exact words from their reply: read it yourself"}]
    if kind == "opt_out":
        listed = any("do-not-contact" in m for m in after)
        checks += [{"ok": listed, "text": "They are on the do-not-contact list" if listed else "They are not on the do-not-contact list yet"},
                   {"ok": not sent, "text": "No email was sent after it" if not sent else "An email was sent after they asked us to stop"}]
    else:
        t = TIMING.search(text)
        checks += [{"ok": not t, "text": f"They mention timing (\u201c{t.group(0)}\u201d): this may be a \u201cnot now\u201d, not a no" if t
                    else "Nothing about timing, so it is not a \u201cnot now\u201d"},
                   {"ok": set(sent) <= {"close"}, "text": "No times were pushed after it" if set(sent) <= {"close"}
                    else "The agent kept selling after the no"}]
    c = _nearest(kind, text, {c["id"]: c for c in json.loads(CASES.read_text())})
    return {"kind": kind, "quote": r.get("quote") or "", "reason": r.get("reason") or "", "rule": RULE[kind], "checks": checks,
            "eval": _case(c, results)}
