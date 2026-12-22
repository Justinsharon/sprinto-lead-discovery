import json

from sprinto_leads import leaddb


def lead(dom, total=60, **k):
    return {"company": dom.split(".")[0], "domain": dom, "verdict": "review", "score": {"total": total},
            "contact": {"name": "Ann", "title": "CTO"}, "email": {"address": f"ann@{dom}", "method": "Hunter", "verified": True}, **k}


def test_every_company_is_kept_once_with_its_history(tmp_path):
    r1 = {"generated_at": "2026-12-20T10:00:00", "leads": [lead("a.test", 50), lead("b.test")]}
    r2 = {"generated_at": "2026-12-22T10:00:00", "leads": [lead("a.test", 70), lead("c.test"), lead("b.test", carried_from="2026-12-20T10:00:00")]}
    assert leaddb.record(tmp_path, r1) == 2
    assert leaddb.record(tmp_path, r2) == 1 and leaddb.record(tmp_path, r2) == 0      # saving again changes nothing
    s = leaddb.summary(tmp_path)
    assert s["companies"] == 3 and s["runs"] == 2 and s["with_email"] == 3
    a = next(r for r in leaddb.rows(tmp_path) if r["domain"] == "a.test")
    assert (a["score"], a["first_seen"], a["last_seen"], a["times_found"]) == (70, r1["generated_at"], r2["generated_at"], 2)
    b = next(r for r in leaddb.rows(tmp_path) if r["domain"] == "b.test")
    assert b["times_found"] == 1                                              # carried over is not found again


def test_backfill_reads_runs_and_carried_companies_and_an_older_run_never_overwrites_newer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "20261222.json").write_text(json.dumps({"generated_at": "2026-12-22T10:00:00", "leads": [lead("a.test", 80)]}))
    (tmp_path / "leads.json").write_text(json.dumps({"generated_at": "2026-12-22T10:00:00", "leads": [
        lead("a.test", 80), lead("old.test", 90, carried_from="2026-12-20T10:00:00")]}))
    leaddb.record(tmp_path, {"generated_at": "2026-12-22T10:00:00", "leads": [lead("a.test", 80)]})
    leaddb.record(tmp_path, {"generated_at": "2026-12-19T10:00:00", "leads": [lead("a.test", 40)]})
    assert leaddb.backfill(tmp_path) == 1                                     # only old.test is new
    a = next(r for r in leaddb.rows(tmp_path) if r["domain"] == "a.test")
    assert (a["score"], a["times_found"], a["first_seen"]) == (80, 2, "2026-12-19T10:00:00")
