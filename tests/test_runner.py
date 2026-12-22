import json
import sys
import time

import pytest

from sprinto_leads import runner as rmod
from sprinto_leads.runner import Runner


def stub(data_dir, sleep=0.0):
    code = (f"import json,time; time.sleep({sleep}); print('12:00:00 feeds: 9 new headlines'); "
            f"print('12:00:01 researching Ex (ex.test)'); print('key sk-secret-123456 leaked'); "
            f"open(r'{data_dir}/leads.json','w').write(json.dumps({{'leads':[{{'company':'New'}}]}}))")
    return [sys.executable, "-c", code]


def wait(r):
    for _ in range(100):
        if not r.status()["running"]:
            return r.status()
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_a_run_from_the_page_streams_its_steps_and_can_be_undone(tmp_path, monkeypatch):
    monkeypatch.setattr(rmod.config, "redact", lambda t: t.replace("sk-secret-123456", "[key redacted]"))
    (tmp_path / "leads.json").write_text(json.dumps({"leads": [{"company": "Old"}]}))
    r = Runner(tmp_path, stub(tmp_path, 0.3))
    assert r.start(50, 999)["companies"] == 10                      # a live run stays small
    with pytest.raises(PermissionError):
        r.start(3, 30)                                                # one at a time
    st = wait(r)
    assert st["code"] == 0 and any("feeds:" in l for l in st["lines"])
    assert not any("sk-secret" in l for l in st["lines"])           # keys never reach the page
    assert json.loads((tmp_path / "leads.json").read_text())["leads"][0]["company"] == "New"
    assert st["can_restore"]
    assert "--keep" not in r.argv                                  # stubbed here; the real argv adds --keep
    r.restore()
    assert json.loads((tmp_path / "leads.json").read_text())["leads"][0]["company"] == "Old"
    assert not r.status()["can_restore"]


def test_runs_per_day_are_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(rmod, "PER_DAY", 1)
    r = Runner(tmp_path, stub(tmp_path))
    r.start(3, 30)
    wait(r)
    with pytest.raises(PermissionError):
        r.start(3, 30)
    assert r.status()["left_today"] == 0
