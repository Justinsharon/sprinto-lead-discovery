"""Gmail connection, sending and the reply watcher, against a fake Google."""
import base64
import email
import json
import os
import stat

import pytest

from sprinto_leads import config, inbox
from sprinto_leads.gmail import SCOPES, TOKEN_URL, Gmail, GmailAuth, strip_quoted
from sprinto_leads.review import Reviewer
from tests.test_sequence2 import LEAD, FakeCal, FakeLLM, offered_first, slots
from sprinto_leads.sequence2 import Scheduler

ME = "growth@sprinto.test"


def text_of(msg):
    return msg.get_payload(0).get_payload(decode=True).decode()


class Resp:
    def __init__(self, code, data):
        self.status_code, self._d = code, data
        self.ok, self.content = code < 400, b"x"

    def json(self):
        return self._d


class FakeGoogle:
    def __init__(self, scope=SCOPES):
        self.scope, self.sent, self.threads, self.refresh_ok = scope, [], {}, True

    def post(self, url, data=None, timeout=None, **kw):
        if url == TOKEN_URL and data["grant_type"] == "authorization_code":
            return Resp(200, {"access_token": "at1", "refresh_token": "rt1", "expires_in": 3600, "scope": self.scope})
        if url == TOKEN_URL:
            return Resp(200, {"access_token": "at2", "expires_in": 3600}) if self.refresh_ok else Resp(400, {"error": "invalid_grant"})
        return Resp(200, {})

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        path = url.split("/users/me", 1)[1]
        if path == "/profile":
            return Resp(200, {"emailAddress": ME})
        if path == "/messages/send":
            mid = f"m{len(self.sent) + 1}"
            tid = json.get("threadId") or f"t{len(self.sent) + 1}"
            msg = email.message_from_bytes(base64.urlsafe_b64decode(json["raw"]))
            self.sent.append({"id": mid, "thread": tid, "msg": msg})
            self.threads.setdefault(tid, []).append(self._m(mid, msg["From"], msg["Subject"], text_of(msg)))
            return Resp(200, {"id": mid, "threadId": tid})
        if path.startswith("/messages/"):
            return Resp(200, {"payload": {"headers": [{"name": "Message-ID", "value": f"<{path.split('/')[2]}@mail>"}]}})
        if path.startswith("/threads/"):
            return Resp(200, {"messages": self.threads.get(path.split("/")[2], [])})
        return Resp(404, {"error": {"message": "nope"}})

    def _m(self, mid, frm, subject, text):
        data = base64.urlsafe_b64encode(text.encode()).decode()
        return {"id": mid, "internalDate": str(1_700_000_000_000 + 1000 * len(self.sent)),
                "payload": {"mimeType": "text/plain", "body": {"data": data},
                            "headers": [{"name": "From", "value": frm}, {"name": "Subject", "value": subject},
                                        {"name": "Message-ID", "value": f"<{mid}@mail>"}]}}

    def reply(self, tid, frm, text):
        self.threads[tid].append(self._m(f"r{sum(len(t) for t in self.threads.values())}", frm, "Re", text))


@pytest.fixture(autouse=True)
def google_client(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(config, "FROM_NAME", "Growth Lead")


def connected(tmp_path, g=None):
    g = g or FakeGoogle()
    gm = Gmail(tmp_path, http=g)
    assert gm.finish("code", "https://x/oauth/google/callback") == ME
    return gm, g


def test_connect_keeps_the_token_private_and_sends(tmp_path):
    gm, g = connected(tmp_path)
    assert gm.connected and gm.status()["email"] == ME and "refresh_token" not in json.dumps(gm.status())
    assert stat.S_IMODE(os.stat(tmp_path / "gmail.json").st_mode) == 0o600
    res = gm.send("mira@ledgerly.test", "SOC 2", "Hi Mira")
    assert res == {"id": "m1", "thread_id": "t1", "message_id": "<m1@mail>", "from": ME}
    m = g.sent[0]["msg"]
    assert m["To"] == "mira@ledgerly.test" and m["From"] == f"Growth Lead <{ME}>" and "Hi Mira" in text_of(m) and "<p>Hi Mira" in m.get_payload(1).get_payload(decode=True).decode()
    gm.send("mira@ledgerly.test", "Re: SOC 2", "times", thread_id="t1", in_reply_to="<r1@mail>")
    assert g.sent[1]["thread"] == "t1" and g.sent[1]["msg"]["In-Reply-To"] == "<r1@mail>"
    gm.disconnect()
    assert not gm.connected


def test_both_gmail_permissions_are_required(tmp_path):
    with pytest.raises(GmailAuth, match="tick both"):
        Gmail(tmp_path, http=FakeGoogle(scope="https://www.googleapis.com/auth/gmail.send")).finish("c", "r")
    assert not (tmp_path / "gmail.json").exists()


def test_revoked_access_asks_to_connect_again(tmp_path):
    gm, g = connected(tmp_path)
    gm._access = {"token": None, "exp": 0}
    g.refresh_ok = False
    with pytest.raises(GmailAuth, match="connect Gmail again"):
        gm.thread("t1")
    assert not gm.connected


def test_strip_quoted_when_gmail_wraps_the_quote_line():
    text = "What times work?\n\nOn Tue, Dec 22, 2026 at 10:44 PM A Long Name <\na.long_name@x.test> wrote:\n\n> Hi Kai"
    assert strip_quoted(text) == "What times work?"
    assert strip_quoted(text.replace("\n", "\r\n")) == "What times work?"


def test_strip_quoted():
    text = "Thursday 3pm works.\n\nOn Mon, 21 Dec 2026 at 10:00, Growth Lead <g@x.test> wrote:\n> Hi Mira\n> old"
    assert strip_quoted(text) == "Thursday 3pm works."
    assert strip_quoted("Yes\n> quoted line\nthanks") == "Yes\nthanks"


def setup_sent(tmp_path, gm):
    res = gm.send("mira@ledgerly.test", "SOC 2", "Hi Mira")
    drafts = {"ledgerly.test": {"versions": [{"v": 1, "subject": "SOC 2", "body": "Hi Mira"}], "status": "approved",
                                "final": {"subject": "SOC 2", "body": "Hi Mira"}}}
    (tmp_path / "drafts.json").write_text(json.dumps(drafts))
    rv = Reviewer(tmp_path, [LEAD], FakeLLM([]))
    rv.mark_sent("ledgerly.test", "mira@ledgerly.test", gmail={**res, "subject": "SOC 2"})
    return rv


def test_watcher_hands_replies_to_the_agent_and_waits_its_turn(tmp_path):
    gm, g = connected(tmp_path)
    rv = setup_sent(tmp_path, gm)
    s = Scheduler(tmp_path, FakeLLM([{"kind": "interested", "note": "keen"}, offered_first]), calendar=FakeCal(slots()))
    assert inbox.check(gm, rv, s) == {"threads": 1, "new_replies": 0, "fed": 0}   # our own email is not a reply

    g.reply("t1", "Mira Shah <mira@ledgerly.test>", "Sounds good, when?\n\nOn Mon, Growth wrote:\n> Hi Mira")
    assert inbox.check(gm, rv, s)["fed"] == 1
    d = rv.book.data["ledgerly.test"]
    assert d["reply_status"] == "interested" and d["inbox"][0]["text"] == "Sounds good, when?" and d["inbox"][0]["fed"]
    assert s.pending("ledgerly.test")["kind"] == "approve_send"
    assert inbox.check(gm, rv, s)["new_replies"] == 0                               # seen once only

    # a second reply while the agent waits for the Growth Lead is kept, and handed over afterwards
    g.reply("t1", "mira@ledgerly.test", "The first one works")
    assert inbox.check(gm, rv, s) == {"threads": 1, "new_replies": 1, "fed": 0}
    p = s.pending("ledgerly.test")
    gm.send("mira@ledgerly.test", "Re: SOC 2", p["draft"]["body"], thread_id="t1", in_reply_to=inbox.last_message_id(d))
    s.resume("ledgerly.test", "approve_send", {"subject": "Re: SOC 2", "body": p["draft"]["body"]})
    assert inbox.check(gm, rv, s)["fed"] == 1                                       # our proposal is skipped
    assert s.pending("ledgerly.test")["kind"] == "approve_booking"


def test_bounce_is_flagged_not_fed(tmp_path):
    gm, g = connected(tmp_path)
    rv = setup_sent(tmp_path, gm)
    s = Scheduler(tmp_path, FakeLLM([]), calendar=FakeCal(slots()))
    g.reply("t1", "Mail Delivery Subsystem <mailer-daemon@googlemail.com>", "Address not found")
    assert inbox.check(gm, rv, s) == {"threads": 1, "new_replies": 1, "fed": 0}
    assert rv.book.data["ledgerly.test"]["bounced"] and not s.started("ledgerly.test")


def test_only_an_approved_draft_can_be_sent(tmp_path):
    (tmp_path / "drafts.json").write_text(json.dumps({"ledgerly.test": {"versions": [{"v": 1}], "status": "pending"}}))
    rv = Reviewer(tmp_path, [LEAD], FakeLLM([]))
    with pytest.raises(ValueError, match="approve"):
        rv.ready_to_send("ledgerly.test", "mira@ledgerly.test")
    with pytest.raises(ValueError, match="To address"):
        rv.ready_to_send("ledgerly.test", "not-an-email")


def test_booking_checks_the_calendar_and_invites_them(tmp_path):
    from sprinto_leads.gmail import CAL_SCOPE, SlotClash

    class Cal(FakeGoogle):
        def __init__(self, busy=()):
            super().__init__(scope=SCOPES)
            self.busy, self.events = list(busy), []

        def request(self, method, url, params=None, json=None, headers=None, timeout=None):
            if "/calendar/v3/" in url:
                if method == "GET":
                    return Resp(200, {"items": self.busy})
                self.events.append({"params": params, "body": json})
                return Resp(200, {"id": "ev1", "htmlLink": "https://calendar.test/ev1", "hangoutLink": "https://meet.test/x"})
            return super().request(method, url, params, json, headers, timeout)

    g = Cal()
    gm, _ = connected(tmp_path, g)
    assert gm.can_book and gm.status()["calendar"]
    res = gm.book("2026-12-23T09:30:00Z", 30, "mira@ledgerly.test", "Sprinto <> Ledgerly", "intro")
    assert res == {"event_id": "ev1", "link": "https://calendar.test/ev1", "meet": "https://meet.test/x"}
    ev = g.events[0]
    assert ev["params"]["sendUpdates"] == "all" and ev["body"]["attendees"] == [{"email": "mira@ledgerly.test"}]
    assert ev["body"]["conferenceData"]["createRequest"]["conferenceSolutionKey"]["type"] == "hangoutsMeet"
    g.busy = [{"status": "confirmed", "start": {"dateTime": "2026-12-23T09:00:00Z"}}]   # a call right before
    with pytest.raises(SlotClash):
        gm.book("2026-12-23T09:30:00Z", 30, "mira@ledgerly.test", "t", "d")


def test_mail_only_sign_in_still_works_but_cannot_book(tmp_path):
    from sprinto_leads.gmail import MAIL_SCOPES
    gm, _ = connected(tmp_path, FakeGoogle(scope=MAIL_SCOPES))
    assert gm.connected and not gm.can_book
    with pytest.raises(GmailAuth, match="Calendar"):
        gm.book("2026-12-23T09:30:00Z", 30, "a@b.test", "t", "d")


def test_strip_quoted_drops_signature_and_footer():
    from sprinto_leads.gmail import strip_quoted
    text = "Sounds good, Tuesday works.\n\n________________________________\nThis email is confidential.\n_____"
    assert strip_quoted(text) == "Sounds good, Tuesday works."
    assert strip_quoted("Yes please.\n-- \nAsha\nHead of Eng") == "Yes please."
    assert strip_quoted("Pros - fast\nCons - none") == "Pros - fast\nCons - none"


def test_existing_customers_never_get_cold_outreach(tmp_path, monkeypatch):
    import pytest
    from sprinto_leads import config
    from sprinto_leads.review import Reviewer
    monkeypatch.setattr(config, "EXISTING_CUSTOMERS", {"ledgerly.test"})
    rv = Reviewer(tmp_path, [{"domain": "ledgerly.test", "verdict": "qualify"}], llm=None)
    with pytest.raises(PermissionError, match="existing Sprinto customer"):
        rv.ready_to_send("ledgerly.test", "mira@ledgerly.test")


def test_demo_day_recipient_overrides_the_address_and_opt_outs_stay_per_company(tmp_path, monkeypatch):
    from sprinto_leads import config
    from sprinto_leads.review import Reviewer
    from sprinto_leads.suppress import Suppression
    monkeypatch.setattr(config, "DEMO_RECIPIENT", "info@demo.test")
    rv = Reviewer(tmp_path, [{"domain": "a.test", "verdict": "qualify"}], llm=None)
    rv.book.data["a.test"] = {"status": "approved", "versions": [], "final": {"subject": "S", "body": "B"}}
    assert rv.ready_to_send("a.test", "someone@a.test")["to"] == "info@demo.test"
    sup = Suppression(tmp_path)
    sup.add("info@demo.test", "a.test")                      # company A opts out in the shared demo inbox
    assert sup.has("info@demo.test", "a.test") and not sup.has("info@demo.test", "b.test")
    sup.add("real@c.test", "c.test")                          # outside the demo inbox, the address is blocked too
    assert sup.has("real@c.test", "other.test")


def test_hubspot_keeps_one_contact_per_company_in_demo_mode(tmp_path, monkeypatch):
    from sprinto_leads import config
    from sprinto_leads.hubspot import HubSpot
    from tests.test_hubspot import FakeHub
    monkeypatch.setattr(config, "DEMO_RECIPIENT", "info@demo.test")
    f = FakeHub()
    hub = HubSpot(tmp_path, "pat-test", f)
    for dom, who in (("a.test", "ann@a.test"), ("b.test", "bob@b.test")):
        lead = {"company": dom, "contact": {"name": "X Y"}, "email": {"address": who}}
        hub.sync(dom, lead, {"final": {"subject": "s", "body": "b"}, "sent": {"to": "info@demo.test", "at": "2026-12-21T10:00:00Z"}}, None)
    emails = sorted(v["email"] for v in f.objects.values() if v.get("email"))
    assert emails == ["ann@a.test", "bob@b.test"]


def test_threads_from_an_earlier_mailbox_do_not_stop_the_others(tmp_path):
    """After connecting a different Gmail account, the old account's threads answer 404."""
    class NewMailbox(FakeGoogle):
        def request(self, method, url, **kw):
            if url.endswith("/threads/old"):
                return Resp(404, {"error": {"message": "Requested entity was not found."}})
            return super().request(method, url, **kw)

    gm, g = connected(tmp_path, NewMailbox())
    rv = setup_sent(tmp_path, gm)
    old = {"status": "sent", "versions": [], "final": {}, "sent": {"to": "x@old.test", "thread_id": "old"}}
    rv.book.data = {"old.test": old, **rv.book.data}          # the old thread is checked first
    s = Scheduler(tmp_path, FakeLLM([{"kind": "interested", "note": "keen"}, offered_first]), calendar=FakeCal(slots()))
    g.reply("t1", "mira@ledgerly.test", "Sounds good, when?")
    assert inbox.check(gm, rv, s)["fed"] == 1
