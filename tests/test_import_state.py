import json

import pytest

from sprinto_leads.import_state import build, write

STATE = {
    "run": {"generated_at": "2026-12-21T09:47:08+00:00", "leads": [{"company": "Ex", "domain": "ex.test"}]},
    "drafts": {
        "ex.test": {"status": "sent", "approved_as": "edited", "versions": [{"v": 1}], "final": {"subject": "s"},
                    "sent": {"to": "me@school.test", "thread_id": "t1"}, "inbox": [{"text": "hi"}], "reply_status": "interested"},
        "real.test": {"status": "sent", "versions": [], "sent": {"to": "ceo@real.test"}},
        "new.test": {"status": "pending", "versions": [{"v": 1}]},
    },
    "feedback": {"version": 3, "records": [{"id": "r1"}], "lessons": [{"id": "l1"}], "store": "postgres"},
    "test_emails": ["me@school.test"], "autopilot": True, "read_only": False,
}


def test_build_keeps_the_research_and_lessons_and_resets_only_test_emails():
    files, reset = build(STATE)
    assert list(files)[-1] == "leads.json" and files["leads.json"] == STATE["run"]
    d = files["drafts.json"]
    assert reset == ["ex.test"] and d["ex.test"]["status"] == "edited" and d["ex.test"]["final"] == {"subject": "s"}
    assert not {"sent", "inbox", "reply_status"} & set(d["ex.test"])
    assert d["real.test"]["status"] == "sent" and d["new.test"]["status"] == "pending"
    assert files["feedback.json"] == {"version": 3, "records": [{"id": "r1"}], "lessons": [{"id": "l1"}]}
    assert STATE["drafts"]["ex.test"]["status"] == "sent"          # the fetched state is not changed


def test_demo_data_and_an_existing_run_are_refused(tmp_path):
    with pytest.raises(ValueError):
        build({**STATE, "run": {"demo": True, "leads": [{}]}})
    files, _ = build(STATE)
    write(tmp_path, files)
    assert json.loads((tmp_path / "feedback.json").read_text())["version"] == 3
    with pytest.raises(SystemExit):
        write(tmp_path, files)
