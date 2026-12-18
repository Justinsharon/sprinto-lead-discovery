import json

from sprinto_leads.drafts import facts_for, personalization
from sprinto_leads.feedback import Store, disagreement, series
from sprinto_leads.hunter import enrich
from sprinto_leads.review import Reviewer

from .fakes import FakeHunter


LEAD = {"company": "Ledgerly", "domain": "ledgerly.test", "verdict": "qualify", "score": {"total": 75},
        "news": {"headline": "Ledgerly raises $30M Series B", "amount": "$30M", "round": "series b", "date": "2026-12-15"},
        "fields": {"compliance_roles": {"value": ["GRC Manager"], "quote": "GRC Manager"},
                   "cloud_stack": {"value": ["AWS"], "quote": "AWS"}},
        "contact": {"name": "Mira Shah", "title": "Head of Security", "rung": 1}}


class DraftLLM:
    """Returns a fixed draft; records whether lessons reached the prompt."""
    def __init__(self):
        self.prompts, self.calls, self.cost_usd = [], 0, 0.0

    def json(self, prompt, system, model=None, max_tokens=0):
        self.prompts.append(prompt)
        if "Work out what she consistently wants" in prompt:
            return {"new": [{"rule": "Open with the hiring signal, not funding", "part": "opening"}], "reinforced": []}
        return {"subject": "Your GRC hire", "body": "Hi Mira, saw Ledgerly is hiring a GRC Manager after the $30M round."}


def test_disagreement_follows_the_knowledge_base_rule():
    d = {"subject": "a", "body": "one two three four"}
    assert disagreement("approve", d, None) == 0
    assert disagreement("reject", d, None) == 100
    assert disagreement("edit", d, {"subject": "a", "body": "one two three five"}) == 20.0


def test_personalization_counts_verified_facts_used():
    facts = facts_for(LEAD)
    assert personalization("Hi Mira, congrats on the $30M round. Your GRC Manager role", facts)["score"] == 67
    assert personalization("Hi Mira, hope you are well", facts)["score"] == 0


def test_review_learns_and_the_next_draft_carries_the_lesson(tmp_path):
    other = {**LEAD, "company": "Brightdesk", "domain": "brightdesk.test",
             "contact": {"name": "Lea Brandt", "title": "CTO", "rung": 3}}
    llm = DraftLLM()
    r = Reviewer(tmp_path, [LEAD, other], llm, read_only=True)   # no thread: drive it by hand
    from sprinto_leads.review import draft_pending
    assert draft_pending(r.leads, r.book, r.store, llm, log=lambda *_: None) == 2
    r.read_only = False
    rec = r.review("ledgerly.test", "edit", "Your GRC hire", "Hi Mira, your GRC Manager opening caught my eye.")
    assert 0 < rec["disagreement"] < 100
    added = r.store.learn(rec, llm)
    assert added and r.store.version == 1
    assert draft_pending(r.leads, r.book, r.store, llm, log=lambda *_: None) == 1   # only the unreviewed lead
    assert "Open with the hiring signal" in llm.prompts[-1]                         # Apply
    assert r.book.latest("brightdesk.test")["lessons_version"] == 1
    assert r.book.data["ledgerly.test"]["status"] == "edited"
    pts = series(r.store.data["records"])
    assert pts[0]["lessons_total"] == 1


def test_unchanged_save_counts_as_approval(tmp_path):
    llm = DraftLLM()
    r = Reviewer(tmp_path, [LEAD], llm, read_only=True)
    from sprinto_leads.review import draft_pending
    draft_pending(r.leads, r.book, r.store, llm, log=lambda *_: None)
    r.read_only = False
    d = r.book.latest("ledgerly.test")
    rec = r.review("ledgerly.test", "edit", d["subject"], d["body"])
    assert rec["action"] == "approve" and rec["disagreement"] == 0


def test_hunter_fills_the_email_and_can_find_a_better_rung():
    lead = {"domain": "acme.test", "fields": {}, "contact": {"name": "Ben Ito", "title": "CTO", "rung": 3}, "alternates": []}
    h = FakeHunter({"acme.test": [{"name": "Ben Ito", "position": "CTO", "email": "ben@acme.test"},
                                  {"name": "Cy Moss", "position": "Head of Compliance", "email": "cy.moss@acme.test"},
                                  {"name": "Al Kim", "position": "Software Engineer", "email": "al@acme.test"}]})
    out = enrich(lead, h)
    assert out["contact"]["name"] == "Cy Moss" and out["email"]["address"] == "cy.moss@acme.test"
    assert out["email"]["verified"] and all(a["name"] != "Al Kim" for a in out["alternates"])
