"""The evals that need no model run with the tests; the rest run with `python -m sprinto_leads evals`."""
import json

import pytest

from sprinto_leads import config, evals
from sprinto_leads.feedback import only_typos
from sprinto_leads.llm import LLMError
from sprinto_leads.scoring import size_fit

CASES = json.loads(evals.CASES.read_text())


@pytest.mark.parametrize("case", [c for c in CASES if c["kind"] == "tool"], ids=lambda c: c["id"])
def test_tool_case(case):
    r = evals.run_one(case, None)
    assert r["pass"], r["got"]


def test_every_case_is_complete_and_can_run():
    assert len({c["id"] for c in CASES}) == len(CASES)
    for c in CASES:
        assert c["severity"] in evals.SEVERITIES and all(c[k] for k in ("point", "input", "expected", "assertion")), c["id"]
        assert c["tool"] in evals.TOOLS if c["kind"] == "tool" else c["kind"] in evals.KINDS and c["check"], c["id"]
    assert {c["tool"] for c in CASES if c["kind"] == "tool"} == set(evals.TOOLS)


def test_a_model_outage_is_not_the_agents_failure_and_still_blocks_shipping():
    class Down:
        def json(self, *a, **k):
            raise LLMError("offline")
    rep = evals.run(Down(), names=("size-600",), log=lambda *a: None)
    assert rep["results"][0]["not_run"] and not rep["ships"] and "Not run" in evals.markdown(rep)


def test_failed_reruns_only_the_failures_on_other_data(monkeypatch):
    seen = []
    monkeypatch.setitem(evals.KINDS, "headline", lambda case, text, llm, f: (seen.append(text), ([], "ok", ""))[1])
    names = ("round-a", "round-b")
    first = evals.run(None, names=names, log=lambda *a: None)
    first["results"][0]["pass"] = False
    seen.clear()
    again = evals.run(None, "failed", first, names=names, log=lambda *a: None)
    case = next(c for c in CASES if c["id"] == first["results"][0]["id"])
    assert seen == [case["fresh"]] and again["ran"] == 1 and again["passed"] == 2


@pytest.mark.parametrize("n,quote,want", [(29, "29 people", "too small"), (30, "30+ people", "unknown"), (45, "45 people", "near"),
                                          (50, "50+ people", "within"), (200, "200 people", "within"), (201, "201 people", "near"),
                                          (251, "251 people", "too large"), (500, "500+ people", "too large"), (None, "", "unknown")])
def test_size_edges(n, quote, want):
    assert size_fit({"headcount": {"value": n, "quote": quote}} if n else {}) == want


def test_only_typos():
    d = lambda t: {"subject": "s", "body": t}
    assert only_typos(d("Congratulatons on it, we saw"), d("Congratulations on it. We saw"))
    assert not only_typos(d("saves 10 hours"), d("saves 100 hours")) and not only_typos(d("do not sell"), d("do sell"))


def test_find_emails_keeps_the_contact_and_skips_sent_leads(tmp_path):
    from sprinto_leads.find_emails import main
    lead = lambda d, name: {"company": d, "domain": d, "verdict": "qualify", "fields": {}, "contact": {"name": name, "title": "CTO", "rung": 3},
                            "email": {"address": "guess@" + d, "confidence": "low"}}
    (tmp_path / "leads.json").write_text(json.dumps({"leads": [lead("a.test", "Bo Roy"), lead("b.test", "Cy Das"), lead("c.test", "Di Rao")]}))
    (tmp_path / "drafts.json").write_text(json.dumps({"c.test": {"status": "sent", "versions": []}}))

    class FakeHunter:
        calls, asked = 0, []

        def domain_people(self, domain):
            self.asked.append(domain)
            return [{"name": "Someone Else", "title": "CISO", "rung": 1, "hunter_email": "ciso@" + domain, "hunter_confidence": 99,
                     "hunter_status": "unknown"}] if domain == "a.test" else []

        def find(self, domain, first, last):
            return {"email": f"{first}@{domain}".lower(), "score": 97, "status": "valid", "position": None}
    h = FakeHunter()
    assert main(tmp_path, [], hunter=h, log=lambda *a: None) == 2 and h.asked == ["a.test", "b.test"]
    out = json.loads((tmp_path / "leads.json").read_text())["leads"]
    assert [l["email"]["address"] for l in out] == ["bo@a.test", "cy@b.test", "guess@c.test"]
    assert out[0]["contact"]["name"] == "Bo Roy" and out[0]["email"]["verified"]
