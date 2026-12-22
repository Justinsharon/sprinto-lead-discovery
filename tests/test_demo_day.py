"""The Demo Day rule: the page shows the real contact, but every email goes to one hard-coded inbox."""
import importlib

import pytest

from sprinto_leads import config


def fresh_config(monkeypatch, **env):
    for k in ("LEADS_REHEARSAL_INBOX", "LEADS_DEMO_RECIPIENT", "LEADS_TEST_EMAILS"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return importlib.reload(config)


def test_the_recipient_is_hard_coded_and_a_rehearsal_inbox_only_replaces_it_while_set(monkeypatch):
    try:
        c = fresh_config(monkeypatch)
        assert c.RECIPIENT == "info@dayoneconsulting.in" == c.DEMO_RECIPIENT and not c.REHEARSAL_INBOX
        assert c.is_test_address("info@dayoneconsulting.in")              # Reset this test works after a dry run
        c = fresh_config(monkeypatch, LEADS_REHEARSAL_INBOX="Me@Example.test")
        assert c.DEMO_RECIPIENT == "me@example.test" and c.is_test_address("me@example.test")
        c = fresh_config(monkeypatch, LEADS_DEMO_RECIPIENT="info@dayoneconsulting.in")
        assert c.DEMO_RECIPIENT == c.RECIPIENT and not c.REHEARSAL_INBOX
    finally:
        fresh_config(monkeypatch)


def test_send_refuses_any_address_but_the_demo_inbox(monkeypatch):
    from sprinto_leads.gmail import Gmail, GmailError
    monkeypatch.setattr(config, "DEMO_RECIPIENT", config.RECIPIENT)
    monkeypatch.setattr(config, "ALERT_EMAIL", "")
    g = Gmail.__new__(Gmail)
    sent = []
    monkeypatch.setattr(Gmail, "email", property(lambda self: "me@school.test"))
    monkeypatch.setattr(Gmail, "_call", lambda self, *a, **k: sent.append(a) or {"id": "1", "threadId": "t"})
    monkeypatch.setattr(Gmail, "_get", lambda self, *a, **k: {})
    with pytest.raises(GmailError):
        g.send("ceo@spiko.test", "s", "b")
    assert not sent
    assert g.send("info@dayoneconsulting.in", "s", "b")["thread_id"] == "t"
    assert g.send("me@school.test", "alert", "b")              # a hand-off alert to the Growth Lead
