from datetime import datetime, timezone

from sprinto_leads.metrics import compute

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)   # a Monday


def ev(at, msg):
    return {"at": at, "msg": msg}


def lead(domain, verdict, email=True):
    return {"domain": domain, "verdict": verdict, "contact": {"name": "A"},
            "email": {"address": f"a@{domain}"} if email else {}}


RUN = {"discovery": {"headlines": 100, "passed_rubric1": 20},
       "leads": [lead("a.com", "qualify"), lead("b.com", "review"), lead("c.com", "review", email=False),
                 lead("d.com", "drop")]}


def by_key(rows):
    return {r["key"]: r for r in rows}


def test_empty_state_has_no_data_not_zero():
    m = compute(RUN, {}, {}, [], NOW)
    f = {r["key"]: r["n"] for r in m["funnel"]}
    assert f["headlines"] == 100 and f["researched"] == 4 and f["fit"] == 3 and f["email"] == 2
    assert f["sent"] == 0 and f["booked"] == 0
    t = by_key(m["targets"])
    assert all(x["status"] == "no_data" for x in t.values())
    assert m["sequence1"]["reply_rate"] is None


def test_funnel_and_targets_from_threads_and_crm():
    drafts = {
        "a.com": {"versions": [1], "status": "sent", "approved_as": "edited", "reply_status": "interested"},
        "b.com": {"versions": [1], "status": "sent", "approved_as": "approved", "reply_status": "not_interested"},
        "c.com": {"versions": [1], "status": "pending"},
        "d.com": {"versions": [1], "status": "rejected"},   # d.com was dropped: not counted
        "old-run.com": {"versions": [1], "status": "approved"},
    }
    s2 = {
        "a.com": {"outcome": "booked", "times_proposed": [{"start": "s1"}, {"start": "s2"}], "log": [
            ev("2026-12-14T10:00:00+05:30", "reply read as interested: keen"),
            ev("2026-12-14T10:30:00+05:30", "proposal sent by the Growth Lead: Tue, Wed"),
            ev("2026-12-15T09:00:00+05:30", "meeting booked: Tue 10:00")]},
        "b.com": {"outcome": "not_interested", "times_proposed": [], "log": [ev("2026-12-14T10:00:00+05:30", "reply read as not_interested: no")]},
    }
    crm = [{"lead_id": "a.com", "outcome": "booked", "meeting": "2026-12-15T04:30:00Z"},
           {"lead_id": "b.com", "outcome": "not_interested"}]
    m = compute(RUN, drafts, s2, crm, NOW)
    f = {r["key"]: r["n"] for r in m["funnel"]}
    assert (f["drafted"], f["approved"], f["sent"], f["replied"], f["interested"], f["proposed"], f["booked"]) == (3, 2, 2, 2, 1, 1, 1)
    t = by_key(m["targets"])
    assert t["lag"]["value"] == 0.5 and t["lag"]["status"] == "met"
    assert t["handoff"]["value"] == 0 and t["handoff"]["status"] == "met"
    assert t["booked5"]["value"] == 100 and t["booked5"]["n"] == 1
    assert t["clashes"]["value"] == 0 and t["clashes"]["status"] == "met"
    assert t["agreement"]["status"] == "no_data"
    s1 = m["sequence1"]
    assert (s1["approved_as_is"], s1["edited"], s1["rejected"], s1["pending"]) == (1, 1, 0, 1)
    assert s1["reply_rate"] == 100 and s1["positive_rate"] == 50
    assert m["outcomes"] == {"booked": 1, "not_interested": 1, "opted_out": 0, "no_response": 0, "handed_off": 0} and m["open_threads"] == 0


def test_young_interested_thread_is_not_counted_as_a_miss_yet():
    s2 = {"a.com": {"log": [ev("2026-12-18T10:00:00+05:30", "reply read as confirms: works")]}}
    t = by_key(compute(RUN, {}, s2, [], NOW)["targets"])
    assert t["booked5"]["status"] == "no_data" and "working days old" in t["booked5"]["note"]


def test_old_unbooked_thread_misses_and_repeats_are_caught():
    s2 = {"a.com": {"times_proposed": [{"start": "s1"}, {"start": "s1"}],
                    "log": [ev("2026-12-01T10:00:00+05:30", "reply read as interested: yes")]}}
    crm = [{"lead_id": "a.com", "outcome": "handed_off"}]
    t = by_key(compute(RUN, {}, s2, crm, NOW)["targets"])
    assert t["booked5"]["value"] == 0 and t["booked5"]["status"] == "missed"
    assert t["clashes"]["value"] == 1 and t["clashes"]["status"] == "missed"
    assert t["handoff"]["value"] == 100 and t["handoff"]["status"] == "missed"


def test_agent_reply_counts_as_proposal():
    from sprinto_leads.metrics import thread_times
    th = {"log": [{"at": "2026-12-21T10:00:00+00:00", "msg": "reply read as question: asks about ISO"},
                  {"at": "2026-12-21T10:01:00+00:00", "msg": "answer reply sent by the agent: Tue 11:00 AM IST"},
                  {"at": "2026-12-22T05:30:00+00:00", "msg": "meeting booked on the calendar, invite sent: Tue"}]}
    t = thread_times(th)
    assert t["interested"] and t["proposed"] and t["booked"]
