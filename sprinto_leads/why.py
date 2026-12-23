"""Why a conversation was closed: the evals' own questions, asked of this one conversation, in code.

Shown under the emails when the latest reply was read as a no. It costs nothing (no model call). The checks are about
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


def _words(t: str) -> set:
    return {w for w in re.findall(r"[a-z]+", t.lower()) if len(w) > 3}


def _nearest(kind: str, text: str, cases: dict) -> dict | None:
    """The case whose wording is closest; the first one when none is."""
    have = [cases[i] for i in NEAR[kind] if i in cases]
    return max(have, key=lambda c: len(_words(c["input"]) & _words(text)), default=None)


def why_closed(view: dict, results: dict | None = None) -> dict | None:
    """None unless their latest reply was read as a no. `results`: the last eval run, {case id: result}."""
    r = (view.get("readings") or [{}])[-1]
    kind = r.get("kind")
    if kind not in RULE:
        return None
    theirs = [h["text"] for h in view.get("history") or [] if h.get("who") == "them" and h.get("at", "") <= r.get("at", "")]
    text = theirs[-1] if theirs else ""
    msgs = [e.get("msg") or "" for e in view.get("log") or []]
    start = max((i for i, m in enumerate(msgs) if m.startswith("reply read as")), default=len(msgs))
    after = msgs[start:]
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
    res = (results or {}).get(c["id"]) if c else None
    return {"kind": kind, "quote": r.get("quote") or "", "reason": r.get("reason") or "", "rule": RULE[kind], "checks": checks,
            "eval": c and {"id": c["id"], "input": c["input"], "expected": c["expected"], "severity": c["severity"],
                           "result": "not run" if not res or res.get("not_run") else "pass" if res.get("pass") else "fail"}}
