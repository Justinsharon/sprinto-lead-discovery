"""Sequence 2: every edge of the graph and every row of the retry table, with a scripted model and calendar."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from sprinto_leads import config
from sprinto_leads.calendly import CalendarTimeout, CalendarUnavailable
from sprinto_leads.sequence2 import Scheduler, working_hour_slots

LEAD = {"company": "Ledgerly", "domain": "ledgerly.test", "contact": {"name": "Mira Shah"},
        "email": {"address": "mira@ledgerly.test"}}
SENT = {"to": "mira@ledgerly.test", "subject": "SOC 2 before your bank deals"}


class FakeLLM:
    """Classifies by the next scripted answer; drafts a plain email listing the times."""
    def __init__(self, answers):
        self.answers = list(answers)

    def json(self, prompt, system, model=None, max_tokens=0):
        if "read a prospect's reply" in system:
            a = self.answers.pop(0)
            return a(prompt) if callable(a) else a
        times = [l[2:] for l in prompt.splitlines() if l.startswith("- ")]
        return {"subject": "Re: x", "body": "Hi Mira,\n" + "\n".join(times)}


class FakeCal:
    def __init__(self, slots=None, fail=None):
        self.slots, self.fail, self.calls = slots or [], list(fail or []), 0
    configured = True

    def free_slots(self):
        self.calls += 1
        if self.fail:
            raise self.fail.pop(0)
        return list(self.slots)


def slots(n=10):
    base = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    return [{"start": (base + timedelta(hours=7 * i)).isoformat().replace("+00:00", "Z"), "url": f"https://calendly.test/s{i}"}
            for i in range(n)]


def offered_first(prompt):
    start = json.loads(prompt.split("so far: ")[1].split("\n")[0])[0]["start"]
    return {"kind": "confirms", "slot": start, "note": "first one works"}


def make(tmp_path, answers, cal=None):
    return Scheduler(tmp_path, FakeLLM(answers), calendar=cal or FakeCal(slots()))


def test_interested_propose_confirm_book_crm(tmp_path):
    s = make(tmp_path, [{"kind": "interested", "note": "keen"}, offered_first])
    v = s.reply("l1", "Sounds good, when?", LEAD, SENT)
    assert v["pending"]["kind"] == "approve_send" and len(v["pending"]["slots"]) == 3
    assert v["calendar_checked"] and v["reply_status"] == "interested" and v["meeting_status"] == "unscheduled"
    for sl in v["pending"]["slots"]:
        assert sl["label"] in v["pending"]["draft"]["body"]
    v = s.resume("l1", "approve_send", {"subject": "Re: x", "body": "edited body"})
    assert v["pending"]["kind"] == "await_reply" and v["meeting_status"] == "pending_confirmation"
    assert len(v["times_proposed"]) == 3 and v["draft"]["body"] == "edited body"
    v = s.reply("l1", "The first one works")
    assert v["pending"]["kind"] == "approve_booking" and v["pending"]["link"].startswith("https://calendly.test/s")
    assert "email=mira%40ledgerly.test" in v["pending"]["link"]
    v = s.resume("l1", "approve_booking", {"booked": True})
    assert v["pending"] is None and v["meeting_status"] == "confirmed" and v["crm_logged"] and v["outcome"] == "booked"
    assert s.crm()[0]["outcome"] == "booked" and s.crm()[0]["meeting"]


def test_counter_proposal_never_repeats_a_slot_and_caps_at_three(tmp_path):
    s = make(tmp_path, [{"kind": "interested"}] + [{"kind": "counter_proposes", "asked_times": []}] * 3)
    v = s.reply("l2", "yes", LEAD, SENT)
    seen = set()
    for rnd in range(1, 4):
        new = {x["start"] for x in v["pending"]["slots"]}
        assert not (new & seen)                    # times_proposed is never offered twice
        seen |= new
        v = s.resume("l2", "approve_send", {})
        v = s.reply("l2", "none of those work")
        assert v["reply_round"] == rnd
    assert v["pending"] is None and v["outcome"] == "handed_off" and "3 rounds" in v["handoff_reason"]
    assert v["crm_logged"]


def test_counter_with_a_free_time_goes_straight_to_booking(tmp_path):
    sl = slots()
    s = make(tmp_path, [{"kind": "interested"}, {"kind": "counter_proposes", "asked_times": [sl[-1]["start"]]}],
             FakeCal(sl))
    s.reply("l3", "yes", LEAD, SENT); s.resume("l3", "approve_send", {})
    v = s.reply("l3", "how about that other time")
    assert v["pending"]["kind"] == "approve_booking" and v["pending"]["slot"]["start"] == sl[-1]["start"]


def test_not_interested_logs_and_ends(tmp_path):
    s = make(tmp_path, [{"kind": "not_interested", "note": "no thanks"}])
    v = s.reply("l4", "Not for us", LEAD, SENT)
    assert v["pending"] is None and v["reply_status"] == "not_interested" and v["outcome"] == "not_interested"
    assert s.crm()[0]["outcome"] == "not_interested"


def test_maybe_gets_a_gentle_follow_up(tmp_path):
    s = make(tmp_path, [{"kind": "interested"}, {"kind": "maybe"}])
    s.reply("l5", "yes", LEAD, SENT); s.resume("l5", "approve_send", {})
    v = s.reply("l5", "not sure, maybe next month")
    assert v["reply_status"] == "maybe" and v["reply_round"] == 1 and v["pending"]["kind"] == "approve_send"


def test_unclear_reply_is_escalated(tmp_path):
    s = make(tmp_path, [{"kind": "unclear", "note": "out of office"}])
    v = s.reply("l6", "I am out of office", LEAD, SENT)
    assert v["outcome"] == "handed_off" and "out of office" in v["handoff_reason"]


def test_confirm_with_no_matching_slot_is_unclear(tmp_path):
    s = make(tmp_path, [{"kind": "interested"}, {"kind": "confirms", "slot": "2099-01-01T00:00:00Z"}])
    s.reply("l7", "yes", LEAD, SENT); s.resume("l7", "approve_send", {})
    assert s.reply("l7", "the second")["outcome"] == "handed_off"


def test_calendar_timeout_retries_then_escalates(tmp_path, monkeypatch):
    monkeypatch.setattr("sprinto_leads.calendly.time.sleep", lambda s: None)
    cal = FakeCal(slots(), fail=[CalendarTimeout("t")] * 2)
    v = make(tmp_path, [{"kind": "interested"}], cal).reply("l8", "yes", LEAD, SENT)
    assert cal.calls == 3 and v["pending"]["kind"] == "approve_send"           # recovered on the 3rd try
    cal = FakeCal(slots(), fail=[CalendarTimeout("t")] * 3)
    v = make(tmp_path / "b", [{"kind": "interested"}], cal).reply("l9", "yes", LEAD, SENT)
    assert cal.calls == 3 and v["outcome"] == "handed_off" and "calendar" in v["handoff_reason"]


def test_calendar_no_access_escalates_at_once(tmp_path):
    cal = FakeCal(slots(), fail=[CalendarUnavailable("refused")])
    v = make(tmp_path, [{"kind": "interested"}], cal).reply("l10", "yes", LEAD, SENT)
    assert cal.calls == 1 and v["outcome"] == "handed_off"


def test_slot_taken_before_booking_proposes_again(tmp_path):
    sl = slots()
    cal = FakeCal(sl)
    s = make(tmp_path, [{"kind": "interested"}, offered_first], cal)
    v = s.reply("l11", "yes", LEAD, SENT)
    first = v["pending"]["slots"][0]["start"]
    s.resume("l11", "approve_send", {})
    cal.slots = [x for x in sl if x["start"] != first]                        # someone else took it
    v = s.reply("l11", "first one")
    assert v["pending"]["kind"] == "approve_send" and v["reply_round"] == 1
    assert first not in {x["start"] for x in v["pending"]["slots"]}


def test_silence_hands_off_and_survives_restart(tmp_path):
    s = make(tmp_path, [{"kind": "interested"}])
    s.reply("l12", "yes", LEAD, SENT); s.resume("l12", "approve_send", {})
    s2 = make(tmp_path, [])                                                    # a restart: state is on disk
    assert s2.pending("l12")["kind"] == "await_reply"
    assert s2.check_silence(datetime.now(timezone.utc) + timedelta(days=1)) == []
    assert s2.check_silence(datetime.now(timezone.utc) + timedelta(days=7)) == ["l12"]
    assert s2.view("l12")["outcome"] == "handed_off"


def test_needs_sequence_1_first_and_a_reply(tmp_path):
    s = make(tmp_path, [])
    with pytest.raises(ValueError):
        s.reply("l13", "hi")
    with pytest.raises(ValueError):
        s.reply("l13", "  ", LEAD, SENT)


def test_working_hours_fallback():
    out = working_hour_slots(days=7, now=datetime(2026, 12, 18, 12, tzinfo=timezone.utc))   # a Friday
    assert out and all(datetime.fromisoformat(s["start"].replace("Z", "+00:00")).weekday() < 5 for s in out)
    h0, h1 = (int(x) for x in config.WORK_HOURS.split("-"))
    from zoneinfo import ZoneInfo
    for s in out:
        t = datetime.fromisoformat(s["start"].replace("Z", "+00:00")).astimezone(ZoneInfo(config.TIMEZONE))
        assert h0 <= t.hour < h1
