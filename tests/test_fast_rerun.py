import json
from datetime import datetime, timezone
from email.utils import format_datetime

from sprinto_leads import config, pipeline
from sprinto_leads.discovery import unlisted_first
from sprinto_leads.fetch import Page


class Feed:
    """Two pages of three funding headlines each; more can be put on top."""
    def __init__(self):
        self.titles, self.log, self.context = [f"Co{i} raises Series B" for i in range(6)], [], ""

    def get(self, url):
        self.log.append({"url": url})
        n = int(url.split("paged=")[1]) if "paged=" in url else 1
        now = format_datetime(datetime.now(timezone.utc))
        items = "".join(f"<item><title>{t}</title><pubDate>{now}</pubDate></item>" for t in self.titles[(n - 1) * 3:n * 3])
        return Page(url, bool(items), 200 if items else 404, "", f"<rss>{items}</rss>", url)


class Model:
    cost_usd = 0.0

    def __init__(self):
        self.calls, self.asked = 0, []

    def json(self, prompt, *a, **k):
        self.calls += 1
        heads = [l.split(". ", 1)[1].split(" --")[0] for l in prompt.split("\n\n")[-1].splitlines()]
        self.asked += heads
        return [{"n": n, "is_funding_round": True, "company": h.split()[0], "round": "series b", "b2b_software": True} for n, h in enumerate(heads)]


class H:
    calls, max_calls, disabled_reason = 0, 0, "off"


def test_a_second_run_reads_and_sorts_only_new_headlines_and_brings_new_companies(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FEEDS", {"f": "https://feed.test/"})
    monkeypatch.setattr(pipeline, "draft_pending", lambda *a, **k: 0)
    monkeypatch.setattr(pipeline, "resolve", lambda r, f, l: {"company": r["company"], "domain": r["company"].lower() + ".test", "news": {}})
    monkeypatch.setattr(pipeline, "research", lambda t, f, l: {**t, "verdict": "drop", "score": {"total": 10}, "fields": {}, "pages": []})
    f, m = Feed(), Model()
    go = lambda: json.loads(pipeline.run(tmp_path, 2, 30, keep=True, fetcher=f, llm=m, hunter=H()).read_text())
    first = {l["company"] for l in go()["leads"]}
    assert len(m.asked) == 6 and len(first) == 2
    f.titles.insert(0, "Newest raises Series B")
    f.log.clear(); m.asked.clear()
    second = go()
    assert m.asked == ["Newest raises Series B"]                      # nothing is asked twice
    assert len(f.log) == 2                                              # stops at the first page it knows
    fresh = {l["company"] for l in second["leads"] if not l.get("carried_from")}
    assert len(fresh) == 2 and not fresh & first and len(second["leads"]) == 4
    assert second["discovery"]["headlines"] == 7


def test_a_company_listed_with_a_news_site_is_researched_again_first():
    kept = [{"company": "Known"}, {"company": "Prozo"}, {"company": "Fresh"}]
    listed = [{"company": "Known", "domain": "known.test"}, {"company": "Prozo", "domain": "inc42.com"}]
    assert [r["company"] for r in unlisted_first(kept, listed)] == ["Prozo", "Fresh", "Known"]


def test_a_failed_refresh_keeps_the_research_that_worked():
    from sprinto_leads.scoring import keep_previous
    prev = {"generated_at": "t0", "leads": [{"company": "A", "domain": "a.test", "verdict": "qualify", "score": {"total": 80}}]}
    out = keep_previous({"leads": [{"company": "A", "domain": "a.test", "verdict": "unresolved", "score": None}]}, prev)
    assert [l["verdict"] for l in out["leads"]] == ["qualify"] and out["leads"][0]["carried_from"] == "t0"
