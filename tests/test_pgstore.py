"""The feedback store on Postgres (Supabase / Neon). Runs only when TEST_DATABASE_URL points at a scratch database."""
import json
import os
import uuid

import pytest

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set TEST_DATABASE_URL to a scratch Postgres to run these")


@pytest.fixture
def db_url():
    import psycopg
    name = "t_" + uuid.uuid4().hex[:8]
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"create database {name}")
    yield URL.rsplit("/", 1)[0] + "/" + name
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"drop database {name} with (force)")


def rec(i, action="edit"):
    return {"lead_id": f"l{i}.test", "company": f"C{i}", "action": action, "rung": 1, "disagreement": 40.0,
            "before": {"subject": "a", "body": "b"}, "after": {"subject": "a2", "body": "b2"}}


def test_round_trip_update_and_delete(tmp_path, db_url):
    from sprinto_leads.feedback import Store
    s = Store(tmp_path / "feedback.json", database_url=db_url)
    assert s.where == "postgres" and s.data == {"version": 0, "records": [], "lessons": []}
    r1, r2 = s.add_record(rec(1)), s.add_record(rec(2, "reject"))
    s.data["lessons"].append({"id": "x1", "rule": "Open with the funding news", "part": "opening", "support": 1,
                              "created": r1["at"], "updated": r1["at"], "from": [r1["id"]]})
    s.data["version"] = 1
    s.save()
    again = Store(tmp_path / "other.json", database_url=db_url)          # a fresh process sees the same data
    assert [r["id"] for r in again.data["records"]] == [r1["id"], r2["id"]]
    assert again.data["lessons"][0]["rule"] == "Open with the funding news" and again.version == 1
    again.data["records"] = [r for r in again.data["records"] if r["id"] != r1["id"]]   # a second review replaces one
    again.data["lessons"][0]["support"] = 3
    again.save()
    third = Store(tmp_path / "x.json", database_url=db_url)
    assert [r["id"] for r in third.data["records"]] == [r2["id"]] and third.data["lessons"][0]["support"] == 3
    assert not (tmp_path / "feedback.json").exists()                        # nothing written to disk


def test_imports_an_existing_file_once(tmp_path, db_url):
    from sprinto_leads.feedback import Store
    old = {"version": 2, "records": [{"id": "r1", "at": "2026-12-20T10:00:00+00:00", **rec(1)}],
           "lessons": [{"id": "x1", "rule": "Keep it short", "support": 2, "updated": "2026-12-20T10:00:00+00:00"}]}
    (tmp_path / "feedback.json").write_text(json.dumps(old))
    s = Store(tmp_path / "feedback.json", database_url=db_url)
    assert s.version == 2 and s.data["records"][0]["id"] == "r1"
    (tmp_path / "feedback.json").write_text(json.dumps({"version": 9, "records": [], "lessons": []}))
    assert Store(tmp_path / "feedback.json", database_url=db_url).version == 2    # the database wins after import


def test_bad_url_never_echoes_the_password(tmp_path):
    from sprinto_leads.feedback import Store
    with pytest.raises(RuntimeError) as e:
        Store(tmp_path / "f.json", database_url="postgresql://u:s3cretpass@127.0.0.1:1/db")
    assert "s3cretpass" not in str(e.value) and "***" in str(e.value)
