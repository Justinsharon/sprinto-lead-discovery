import json
import shutil
import threading
import time
import urllib.request
from pathlib import Path

from examples.make_demo import DemoLLM, scripted_email
from sprinto_leads import server

EX = Path(__file__).resolve().parent.parent / "examples"


def call(port, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_review_over_http_learns_and_redrafts(tmp_path):
    # a live data dir: the demo's leads, with only first drafts (no reviews yet)
    shutil.copy(EX / "demo_leads.json", tmp_path / "leads.json")
    drafts = json.loads((EX / "drafts.json").read_text())
    for d in drafts.values():
        d.update(status="pending", versions=d["versions"][:1])
        d.pop("review_id", None); d.pop("final", None)
    (tmp_path / "drafts.json").write_text(json.dumps(drafts))
    port = 8791
    threading.Thread(target=server.serve, args=(port, tmp_path, DemoLLM()), daemon=True).start()
    time.sleep(0.5)

    code, st = call(port, "/api/state")
    assert code == 200 and not st["read_only"] and st["feedback"]["version"] == 0
    mine = scripted_email("ledgerly.test", "Ledgerly", "Mira", level=3, ideal=True)
    code, res = call(port, "/api/review", {"lead_id": "ledgerly.test", "action": "edit", **mine})
    assert code == 200 and res["record"]["disagreement"] > 30
    code, res = call(port, "/api/review", {"lead_id": "ledgerly.test", "action": "approve"})
    assert code == 400 and "already reviewed" in res["error"]          # one review per draft

    for _ in range(50):                                                 # worker: learn, then redraft the rest
        st = call(port, "/api/state")[1]
        if st["feedback"]["version"] == 1 and st["drafts"]["northwind.test"]["versions"][-1]["lessons_version"] == 1:
            break
        time.sleep(0.1)
    assert st["feedback"]["lessons"], "a lesson was learned"
    assert st["drafts"]["northwind.test"]["versions"][-1]["lessons_version"] == 1
    assert st["drafts"]["ledgerly.test"]["status"] == "edited"
    assert len(st["series"]) == 1
    assert call(port, "/api/review", {"lead_id": "nope.test", "action": "approve"})[0] == 400
    assert (tmp_path / "feedback.json").exists()


def test_login_required_when_password_set(tmp_path, monkeypatch):
    import base64
    monkeypatch.setenv("LEADS_DASHBOARD_PASSWORD", "s3cret")
    port = 8792
    threading.Thread(target=server.serve, args=(port, tmp_path, DemoLLM()), daemon=True).start()
    time.sleep(0.5)
    assert call(port, "/healthz") == (200, {"ok": True})          # health check needs no login
    for path, body in (("/api/state", None), ("/api/review", {"lead_id": "x"})):
        try:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                   data=json.dumps(body).encode() if body else None), timeout=5)
            assert False, "expected 401"
        except urllib.error.HTTPError as e:
            assert e.code == 401 and "Basic" in e.headers["WWW-Authenticate"]
    ok = urllib.request.Request(f"http://127.0.0.1:{port}/api/state",
                                headers={"Authorization": "Basic " + base64.b64encode(b"growth:s3cret").decode()})
    with urllib.request.urlopen(ok, timeout=5) as r:
        assert r.status == 200
    assert not server.check_auth("Basic " + base64.b64encode(b"growth:wrong").decode(), "growth", "s3cret")


def test_refuses_public_interface_without_password(tmp_path, monkeypatch):
    import pytest
    monkeypatch.delenv("LEADS_DASHBOARD_PASSWORD", raising=False)
    with pytest.raises(SystemExit):
        server.serve(8793, tmp_path, DemoLLM(), host="0.0.0.0")


def test_auth_hardening(tmp_path, monkeypatch):
    import base64
    monkeypatch.setenv("LEADS_DASHBOARD_PASSWORD", "s3cret")
    port = 8794
    threading.Thread(target=server.serve, args=(port, tmp_path, DemoLLM()), daemon=True).start()
    time.sleep(0.5)
    good = "Basic " + base64.b64encode(b"growth:s3cret").decode()

    def status(path, method="GET", headers=None, data=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    assert status("/dashboard/index.html", "HEAD") == 401                       # HEAD is not a way around the login
    assert status("/dashboard/../README.md", headers={"Authorization": good}) == 404   # no escaping the served dirs
    assert status("/api/redraft", "POST", {"Authorization": good, "Content-Type": "text/plain"}, b"{}") == 415
    assert not server.check_auth("Basic " + base64.b64encode("grówth:s3cret".encode()).decode(), "growth", "s3cret")
    assert not server.check_auth("Basic !!notbase64", "growth", "s3cret")


def test_review_keeps_an_edited_recipient(tmp_path):
    import pytest
    from sprinto_leads.review import Reviewer
    shutil.copy(EX / "demo_leads.json", tmp_path / "leads.json")
    drafts = json.loads((EX / "drafts.json").read_text())
    for d in drafts.values():
        d.update(status="pending", versions=d["versions"][:1]); d.pop("review_id", None); d.pop("final", None)
    (tmp_path / "drafts.json").write_text(json.dumps(drafts))
    leads = json.loads((tmp_path / "leads.json").read_text())["leads"]
    r = Reviewer(tmp_path, leads, DemoLLM())
    ids = [lid for lid in drafts if any(l.get("domain") == lid for l in leads)]
    with pytest.raises(ValueError):
        r.review(ids[0], "approve", to="not-an-email")
    r.review(ids[0], "approve", to="Someone.Else@ledgerly.test")
    assert r.book.data[ids[0]]["to"] == "Someone.Else@ledgerly.test"
    found = next(l for l in leads if l["domain"] == ids[1])["email"]["address"]
    r.review(ids[1], "approve", to=found)                         # unchanged: nothing extra stored
    assert "to" not in r.book.data[ids[1]]
