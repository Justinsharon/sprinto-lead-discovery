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
    assert call(port, "/api/sent", {"lead_id": "ledgerly.test", "to": "x"})[0] == 400
    assert call(port, "/api/sent", {"lead_id": "ledgerly.test", "to": "mira@ledgerly.test"})[0] == 200
    assert call(port, "/api/reply", {"lead_id": "ledgerly.test", "reply_status": "interested"})[0] == 200
    code, res = call(port, "/api/review", {"lead_id": "ledgerly.test", "action": "approve"})
    assert code == 400 and "already sent" in res["error"]               # sent is final
    assert call(port, "/api/state")[1]["drafts"]["ledgerly.test"]["reply_status"] == "interested"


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


def test_edit_again_then_send_and_reply(tmp_path):
    import pytest
    from sprinto_leads.review import Reviewer
    shutil.copy(EX / "demo_leads.json", tmp_path / "leads.json")
    drafts = json.loads((EX / "drafts.json").read_text())
    for d in drafts.values():
        d.update(status="pending", versions=d["versions"][:1]); d.pop("review_id", None); d.pop("final", None)
    (tmp_path / "drafts.json").write_text(json.dumps(drafts))
    leads = json.loads((tmp_path / "leads.json").read_text())["leads"]
    r = Reviewer(tmp_path, leads, DemoLLM())
    lid = next(lid for lid in drafts if any(l.get("domain") == lid for l in leads))
    with pytest.raises(ValueError):
        r.mark_sent(lid, "a@b.test")                  # not approved yet
    r.review(lid, "approve")
    first = r.book.data[lid]["review_id"]
    r.review(lid, "edit", "New subject", "New body")   # a second look is allowed...
    d = r.book.data[lid]
    assert d["status"] == "edited" and d["final"]["subject"] == "New subject"
    ids = [x["id"] for x in r.store.data["records"]]
    assert first not in ids and d["review_id"] in ids  # ...and replaces the first review
    with pytest.raises(ValueError):
        r.set_reply(lid, "interested")                # nothing sent yet
    r.mark_sent(lid, "Person@ledgerly.test")
    assert r.book.data[lid]["status"] == "sent" and r.book.data[lid]["reply_status"] == "no_reply"
    with pytest.raises(ValueError):
        r.review(lid, "approve")                      # sent is final
    with pytest.raises(ValueError):
        r.set_reply(lid, "bogus")
    r.set_reply(lid, "interested")
    assert json.loads((tmp_path / "drafts.json").read_text())[lid]["reply_status"] == "interested"


def test_gmail_sign_in_needs_a_state_this_server_issued(tmp_path, monkeypatch):
    from sprinto_leads import config
    shutil.copy(EX / "demo_leads.json", tmp_path / "leads.json")
    port = 8793
    threading.Thread(target=server.serve, args=(port, tmp_path, DemoLLM()), daemon=True).start()
    time.sleep(0.5)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(NoRedirect)

    def get(path):
        try:
            r = opener.open(f"http://127.0.0.1:{port}{path}", timeout=5)
            return r.status, r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.headers

    assert get("/oauth/google/start")[0] == 409                      # no OAuth client set: explains, no redirect
    assert call(port, "/api/state")[1]["gmail"] == {"configured": False, "connected": False, "email": "", "calendar": False,
                                                     "last_check": None, "error": None}
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "secret")
    code, h = get("/oauth/google/start")
    assert code == 302 and h["Location"].startswith("https://accounts.google.com/") and "state=" in h["Location"]
    code, h = get("/oauth/google/callback?code=abc&state=forged")      # a state we never issued is refused
    assert code == 302 and "sign-in%20expired" in h["Location"] and not (tmp_path / "gmail.json").exists()
    code, res = call(port, "/api/gmail/send", {"lead_id": "ledgerly.test", "to": "mira@ledgerly.test"})
    assert code == 400 and "approve" in res["error"]


def test_only_test_addresses_can_be_reset(monkeypatch):
    from sprinto_leads import config
    monkeypatch.setattr(config, "TEST_EMAILS", ["me@example.org", "@test.example"])
    assert config.is_test_address("Me@Example.org") and config.is_test_address("a@test.example")
    assert not config.is_test_address("ceo@prospect.com") and not config.is_test_address("")


def test_public_mode_opens_without_a_login(tmp_path, monkeypatch):
    from sprinto_leads import config
    monkeypatch.setenv("LEADS_DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "PUBLIC", True)
    port = 8796
    threading.Thread(target=server.serve, args=(port, tmp_path, DemoLLM()), daemon=True).start()
    time.sleep(0.5)
    code, state = call(port, "/api/state")
    assert code == 200 and state["public"] is True


def test_export_needs_its_token_and_leaves_the_old_accounts_behind(tmp_path, monkeypatch):
    import io
    import sqlite3
    import tarfile
    monkeypatch.setattr(server.config, "PUBLIC", True)
    shutil.copy(EX / "demo_leads.json", tmp_path / "leads.json")
    (tmp_path / "gmail.json").write_text('{"refresh_token": "old"}')
    (tmp_path / "hubspot.json").write_text("{}")
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "r1.json").write_text("{}")
    with sqlite3.connect(tmp_path / "sequence2.sqlite") as c:
        c.execute("create table t (x)"); c.execute("insert into t values (1)")
    port = 8798
    threading.Thread(target=server.serve, args=(port, tmp_path, DemoLLM()), daemon=True).start()
    time.sleep(0.5)

    def get(token):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/export",
                                     headers={"Authorization": f"Bearer {token}"} if token else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""

    assert get("")[0] == 404                                    # off: no token set on the host
    monkeypatch.setenv("LEADS_EXPORT_TOKEN", "short")
    assert get("short")[0] == 404                               # too short to count
    monkeypatch.setenv("LEADS_EXPORT_TOKEN", "x" * 32)
    assert get("")[0] == 404 and get("y" * 32)[0] == 404
    code, body = get("x" * 32)
    assert code == 200
    out = tmp_path / "out"
    with tarfile.open(fileobj=io.BytesIO(body)) as tar:
        names = set(tar.getnames())
        tar.extractall(out, filter="data")
    assert {"leads.json", "runs/r1.json", "sequence2.sqlite", "feedback.json"} <= names
    assert not names & {"gmail.json", "hubspot.json"}
    assert sqlite3.connect(out / "sequence2.sqlite").execute("select x from t").fetchone() == (1,)
    assert "records" in json.loads((out / "feedback.json").read_text())
