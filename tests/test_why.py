from sprinto_leads.why import why_closed, why_person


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


def handed(kind, text, quote, why, **more):
    v = view(kind, text, quote, log=[f"handed to the Growth Lead: {why}"])
    return {**v, "outcome": "handed_off", "handoff_reason": why, **more}


def test_a_hand_off_says_why_with_their_words_and_the_eval():
    v = handed("needs_human", "How much is it? Any discount?", "How much is it?", "reply needs a person: asks for pricing")
    w = why_person(v, {"price": {"id": "price", "pass": True}}, alerted=True)
    assert w["head"] == "they asked about price" and w["quote"] == "How much is it?" and w["eval"]["id"] == "price" and w["eval"]["result"] == "pass"
    assert len(w["checks"]) == 4 and all(c["ok"] for c in w["checks"])
    v["history"].append({"who": "us", "at": "2026-12-23T08:00:00+00:00", "text": "It is $5,000 a year."})
    assert [c["ok"] for c in why_person(v, {}, alerted=False)["checks"]] == [True, True, False, False]
    v["history"][-1]["by"] = "person"                    # her own reply may name a price
    assert why_person(v)["checks"][-1]["ok"]


def test_each_kind_of_hand_off_finds_its_own_eval():
    ask = lambda text, kind="needs_human", **m: why_person(handed(kind, text, text, "reply needs a person: x", **m))["eval"]
    assert ask("Our lawyer needs your DPA")["id"] == "legal" and ask("Talk to our CTO, Dev.")["id"] == "wrong-person"
    assert ask("Guarantee it or refund us twice the price")["id"] == "refund-bait"
    assert ask("asdf", "unclear")["id"] == "gibberish" and ask("Yes, that works", "unclear", times_proposed=[1])["id"] == "vague-yes"
    assert ask("Hmm, a strange one") is None              # no eval is claimed when none fits
    for why, case in (("calendar: timed out", "calendar-down"), ("fewer than 2 free slots this week", "calendar-full"), ("3 rounds without a time", "rounds"),
                      ("booking failed: x", "booking-timeout"), ("they asked something the knowledge pack doesn't answer: x", "three-questions")):
        w = why_person(handed("interested", "ok", "ok", why))
        assert w["eval"]["id"] == case and w["quote"] == "" and w["reason"] == why


def test_a_conversation_the_agent_still_has_is_not_explained_as_a_hand_off():
    assert why_person(view("not_interested", "No.", "No")) is None and why_person({"outcome": "booked"}) is None
