"""What the live page shows: the exact words behind a reading, the reply time, and the company named in every email."""
from sprinto_leads.drafts import write_draft
from sprinto_leads.metrics import reply_seconds
from sprinto_leads.sequence2 import exact_words


def test_exact_words_must_be_in_the_reply():
    reply = "Thanks for writing.\nWe\u2019ve looked at a few tools."
    assert exact_words("\u201cwe've looked at a few tools\u201d", reply) == "We've looked at a few tools"
    assert exact_words("we love it", reply) == "" and exact_words(None, reply) == ""


def test_reply_time_runs_from_the_email_arriving_to_the_agents_answer():
    at = lambda s: f"2026-12-22T10:00:{s:02d}+00:00"
    th = {"history": [{"who": "us", "at": at(0), "text": "hi"}, {"who": "them", "at": at(14), "text": "tell me more"}, {"who": "us", "at": at(20), "text": "sure"},
                      {"who": "them", "at": at(30), "text": "ok"}, {"who": "us", "at": at(50), "text": "typed by a person"}],
          "log": [{"at": at(20), "msg": "answer reply sent by the agent"}, {"at": at(50), "msg": "answer reply sent by the Growth Lead"}]}
    drafts = {"a.test": {"inbox": [{"at": at(12), "text": "tell me more\n"}]}}
    assert reply_seconds(drafts, {"a.test": th}) == [8.0]        # 12 -> 20, not from when the agent first looked
    assert reply_seconds({}, {}) == []


def test_every_email_names_the_company():
    lead = {"company": "Acme", "domain": "acme.test", "contact": {"name": "Bo Roy", "title": "CTO"}, "fields": {}, "news": {}}

    class LLM:
        n = 0

        def json(self, *a, **k):
            self.n += 1
            return {"subject": "Faster bank deals", "body": "Hi Bo, your team is growing." if self.n == 1 else "Hi Bo, Acme is growing."}
    m = LLM()
    d = write_draft(lead, m, [], [], 0)
    assert "Acme" in d["body"] and d["subject"] == "Acme: Faster bank deals" and m.n == 2
