import json
import sys
import time

import pytest

from sprinto_leads.evals import CASES
from sprinto_leads.runner import EvalRunner


def test_the_page_starts_the_evals_in_their_own_process_and_shows_every_case(tmp_path):
    first = json.loads(CASES.read_text())[0]["id"]
    (tmp_path / "evals.json").write_text(json.dumps({"at": "2026-12-22T10:00:00+00:00", "results": [{"id": first, "pass": True, "got": "ok"}]}))
    r = EvalRunner(tmp_path, [sys.executable, "-c", "import sys,time; print('pass  High a'); print('FAIL  Low b'); time.sleep(.5); sys.exit(1)"])
    s = r.status()
    assert s["cases"][0]["result"]["pass"] and s["cases"][1]["result"] is None and len(s["cases"]) > 100
    assert r.start("failed")["running"]
    with pytest.raises(PermissionError):
        r.start("")
    for _ in range(50):
        if not r.status()["running"]:
            break
        time.sleep(.1)
    s = r.status()
    assert not s["running"] and s["done"] == 2 and s["error"] == ""      # exit code 1 means a case failed, not the run


def test_only_two_kinds_of_run_are_accepted(tmp_path):
    with pytest.raises(ValueError):
        EvalRunner(tmp_path).start("--data /etc")


def test_running_one_case_again_updates_the_kept_table(tmp_path, monkeypatch):
    import types
    from sprinto_leads import __main__ as cli, evals as ev
    row = lambda i, ok: {"id": i, "severity": "Critical", "point": "p", "input": "i", "expected": "e", "assertion": "a", "pass": ok, "got": "g"}
    (tmp_path / "evals.json").write_text(json.dumps(ev.report([row("a", False), row("b", True)])))
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    (tmp_path / "docs").mkdir()
    monkeypatch.setattr("sprinto_leads.llm.LLM", lambda *a, **k: None)
    monkeypatch.setattr(ev, "run", lambda *a, **k: ev.report([row("a", True)]))
    assert cli.evals(types.SimpleNamespace(data=str(tmp_path), only=None, case=["a"])) == 0
    kept = json.loads((tmp_path / "evals.json").read_text())
    assert kept["passed"] == 2 and kept["total"] == 2
