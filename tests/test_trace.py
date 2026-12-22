import json

from sprinto_leads import pipeline
from sprinto_leads.fetch import Fetcher, Page


class F:
    log = []
    context = ""


class L:
    calls, cost_usd = 0, 0.0


class H:
    calls, max_calls, disabled_reason = 0, 0, "off"


def test_run_writes_an_ordered_trace_without_fetching(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "draft_pending", lambda *a, **k: 0)
    f = F()
    f.log = [{"url": "https://ex.test/", "ok": True, "status": 200, "reason": "", "at": 1.0, "lead": "Ex"}]
    path = pipeline.run(tmp_path, 5, 7, fetcher=f, llm=L(), hunter=H(), extra={"demo": True},
                        targets=[{"company": "Ex", "domain": None, "news": {}}])
    t = json.loads(path.read_text())["trace"]
    assert [e["at"] for e in t] == sorted(e["at"] for e in t)
    assert any(e["phase"] == "fetch" and e["lead"] == "Ex" for e in t)
    assert any("wrote" in e["msg"] for e in t) is False      # the trace is saved before the final line


def test_real_fetcher_logs_each_page(monkeypatch):
    f = Fetcher(context="Ex")
    monkeypatch.setattr(f, "_get", lambda url: Page(url, True, 200, html="hello"))
    assert f.get("https://ex.test/").ok
    assert f.log[0]["chars"] == 5 and f.log[0]["lead"] == "Ex"


def test_companies_are_researched_at_once_and_keep_their_order(tmp_path, monkeypatch):
    import threading
    import time
    seen = []

    def slow(t, fetcher, llm):
        seen.append(threading.current_thread().name)
        time.sleep(0.3)
        return {**t, "verdict": "drop", "fields": {}, "pages": [], "rejected": [], "fetches_used": 0, "score": None}
    monkeypatch.setattr(pipeline, "research", slow)
    monkeypatch.setattr(pipeline, "draft_pending", lambda *a, **k: 0)
    targets = [{"company": f"C{i}", "domain": f"c{i}.test", "news": {}} for i in range(6)]
    start = time.time()
    path = pipeline.run(tmp_path, 6, 7, fetcher=F(), llm=L(), hunter=H(), targets=targets)
    assert time.time() - start < 1.2 and len(set(seen)) > 1                  # not 6 x 0.3 s in turn
    assert [l["company"] for l in json.loads(path.read_text())["leads"]] == [f"C{i}" for i in range(6)]


def test_a_run_that_finds_nothing_keeps_the_leads_it_had(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "draft_pending", lambda *a, **k: 0)
    (tmp_path / "leads.json").write_text(json.dumps({"leads": [{"company": "Kept"}]}))
    pipeline.run(tmp_path, 5, 7, fetcher=F(), llm=L(), hunter=H(), targets=[])
    assert json.loads((tmp_path / "leads.json").read_text())["leads"] == [{"company": "Kept"}]
    assert list((tmp_path / "runs").glob("*.json"))


def test_a_run_whose_model_calls_all_fail_writes_nothing(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(pipeline, "read_feeds", lambda f, d, known=(): [{"headline": "X raises", "summary": "", "date": None}])
    monkeypatch.setattr(pipeline, "triage", lambda items, llm: [])
    with pytest.raises(SystemExit):
        pipeline.run(tmp_path, 5, 7, fetcher=F(), llm=L(), hunter=H())
    assert not (tmp_path / "leads.json").exists()
