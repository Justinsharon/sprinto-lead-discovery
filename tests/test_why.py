from sprinto_leads.why import why_closed


def view(kind, text, quote, *sent, log=()):
    at = "2026-12-23T09:00:00+00:00"
    return {"readings": [{"at": at, "kind": kind, "reason": "They said no", "quote": quote}],
            "history": [{"who": "us", "at": at, "text": "Hi"}, {"who": "them", "at": at, "text": text}],
            "log": [{"at": at, "msg": "propose reply sent by the agent: Tue"}, {"at": at, "msg": f"reply read as {kind}: They said no"},
                    *({"at": at, "msg": m} for m in log), *({"at": at, "msg": f"{s} reply sent by the agent"} for s in sent)]}


def test_a_clear_no_shows_their_words_and_the_eval_that_covers_it():
    w = why_closed(view("not_interested", "We already use Drata and are happy.", "We already use Drata", "close"),
                   {"have-vendor": {"id": "have-vendor", "pass": True}})
    assert w["quote"] == "We already use Drata" and all(c["ok"] for c in w["checks"])
    assert w["eval"]["id"] == "have-vendor" and w["eval"]["result"] == "pass"


def test_a_no_about_timing_and_a_pitch_after_the_no_are_flagged():
    w = why_closed(view("not_interested", "Not for us this quarter.", "Not for us", "propose"))
    assert [c["ok"] for c in w["checks"]] == [True, False, False] and "this quarter" in w["checks"][1]["text"]
    assert w["eval"]["result"] == "not run"


def test_an_opt_out_must_be_listed_and_silent():
    ok = view("opt_out", "Please stop emailing me.", "stop emailing me", log=["asked not to be emailed: on the do-not-contact list, no reply sent"])
    assert all(c["ok"] for c in why_closed(ok)["checks"])
    assert [c["ok"] for c in why_closed(view("opt_out", "Stop.", "", "close"))["checks"]] == [False, False, False]


def test_nothing_is_shown_while_they_are_still_open():
    assert why_closed(view("interested", "Tell me more", "Tell me more")) is None and why_closed({}) is None
