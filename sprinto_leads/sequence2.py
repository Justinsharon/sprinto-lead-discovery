"""Sequence 2: schedule the call. Runs only after Sequence 1 (send and wait) gets a reply.

    reply ─► classify ─┬ interested / maybe / counter ─► check_calendar ─► draft_proposal ─► approve_send ─► await_reply ─┐
                       │                               (or a time they asked for is free) ─► verify_slot ─► approve_booking │
                       ├ confirms a proposed time ─► verify_slot ─► approve_booking ─► update_crm ─► end                  │
                       ├ not interested ─► update_crm ─► end                                                              │
                       └ unclear / 3 rounds / silent / calendar down ─► hand_off ─► update_crm ─► end                    │
         ◄──────────────────────────────────────────────── the next reply ─────────────────────────────────────────────────┘

The model decides what a reply means and writes the proposal; plain code does everything else. Every email and
every booking stops at a human gate (LangGraph `interrupt`): this module never sends email and never books on its
own. State lives in a SQLite checkpointer next to the other data, so a restart resumes each lead where it stopped.
"""
import json
import operator
import sqlite3
import threading
import urllib.parse
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Annotated, TypedDict
from zoneinfo import ZoneInfo

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import config
from .calendly import CalendarTimeout, CalendarUnavailable, Calendly, with_retries
from .feedback import LOCK

REPLY_KINDS = ("interested", "confirms", "counter_proposes", "maybe", "not_interested", "unclear")


class State(TypedDict, total=False):
    # the six fields the deck fixes before the agent runs
    reply_status: str          # no_reply | interested | maybe | not_interested
    calendar_checked: bool
    times_proposed: list       # every slot ever offered: {"start", "label", "url"}
    reply_round: int           # 0 = first proposal; +1 per counter-proposal or maybe
    meeting_status: str        # unscheduled | pending_confirmation | confirmed
    crm_logged: bool
    # identity and working values
    lead_id: str
    company: str
    contact_name: str
    contact_email: str
    subject: str               # the thread's subject, for "Re:"
    last_reply: str
    reply_kind: str
    reply_note: str
    asked_times: list          # ISO times the prospect suggested
    candidates: list           # slots about to be proposed
    draft: dict
    slot: dict                 # the slot about to be / that was booked
    waiting_since: str
    outcome: str               # booked | not_interested | handed_off
    handoff_reason: str
    log: Annotated[list, operator.add]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _tz() -> ZoneInfo:
    return ZoneInfo(config.TIMEZONE)


def label(iso: str) -> str:
    t = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(_tz())
    return t.strftime("%a %d %b, %I:%M %p").replace(" 0", " ") + " " + (t.tzname() or "")


def _ev(msg: str) -> list:
    return [{"at": _now().isoformat(timespec="seconds"), "msg": msg}]


def working_days_between(a: datetime, b: datetime) -> int:
    d, n = a.astimezone(_tz()).date(), 0
    while d < b.astimezone(_tz()).date():
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


# --- calendar ----------------------------------------------------------------------------------
def working_hour_slots(days: int = 7, now: datetime | None = None) -> list[dict]:
    """Fallback when no Calendly token is set: every meeting-length slot in working hours, weekdays,
    from tomorrow on. It does not know about existing meetings, so the Growth Lead checks on booking."""
    tz, now = _tz(), (now or _now())
    h0, h1 = (int(x) for x in config.WORK_HOURS.split("-"))
    out, d = [], now.astimezone(tz).date()
    for _ in range(days):
        d += timedelta(days=1)
        if d.weekday() >= 5:
            continue
        t = datetime.combine(d, time(h0), tz)
        while t + timedelta(minutes=config.MEETING_MINUTES) <= datetime.combine(d, time(h1), tz):
            out.append({"start": t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), "url": None})
            t += timedelta(minutes=config.MEETING_MINUTES)
    return out


def spread(slots: list[dict], taken: set, n: int) -> list[dict]:
    """Pick n slots on different days, alternating morning and afternoon, skipping any offered before."""
    tz, picked, days = _tz(), [], set()
    free = [s for s in slots if s["start"] not in taken]
    for want_pm in [False, True] * n:
        for s in free:
            t = datetime.fromisoformat(s["start"].replace("Z", "+00:00")).astimezone(tz)
            if t.date() in days or (t.hour >= 13) != want_pm:
                continue
            picked.append(s); days.add(t.date())
            break
        if len(picked) == n:
            break
    for s in free:                                  # not enough distinct days: fill with whatever is free
        if len(picked) >= n:
            break
        if s not in picked:
            picked.append(s)
    return sorted(picked, key=lambda s: s["start"])


def booking_link(slot: dict, st: State) -> str:
    if slot.get("url"):                             # Calendly's page for that exact time, prefilled
        q = urllib.parse.urlencode({"name": st.get("contact_name") or "", "email": st.get("contact_email") or ""})
        return slot["url"] + ("&" if "?" in slot["url"] else "?") + q
    start = datetime.fromisoformat(slot["start"].replace("Z", "+00:00"))
    end = start + timedelta(minutes=config.MEETING_MINUTES)
    fmt = "%Y%m%dT%H%M%SZ"
    return "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode({
        "action": "TEMPLATE", "text": f"Sprinto <> {st.get('company')}",
        "dates": f"{start.strftime(fmt)}/{end.strftime(fmt)}", "add": st.get("contact_email") or "",
        "details": "Intro call about SOC 2 / ISO 27001 readiness."})


# --- prompts -----------------------------------------------------------------------------------
CLASSIFY_SYSTEM = ("You read a prospect's reply to a sales email that offered meeting times. Decide what they "
                   "mean. Reply with JSON only.")
DRAFT_SYSTEM = ("You write short replies for Sprinto's Growth Lead to book a 30-minute intro call. The Growth "
                "Lead reviews every word before sending. Reply with JSON only.")


def classify_prompt(st: State) -> str:
    offered = [{"start": s["start"], "label": s["label"]} for s in st.get("times_proposed", [])]
    return f"""Today is {_now().astimezone(_tz()).strftime('%A %d %B %Y')} (time zone {config.TIMEZONE}).
Times we offered so far: {json.dumps(offered) if offered else "none yet"}

Their reply:
<<<
{st.get('last_reply', '')[:4000]}
>>>

Return {{"kind": one of {list(REPLY_KINDS)},
 "slot": the "start" value of the offered time they accept (only for confirms, copied exactly),
 "asked_times": ISO 8601 times with offset that they suggest instead (only for counter_proposes; [] if vague),
 "note": one short sentence on what they said}}.
Rules: confirms = they accept one of the offered times. counter_proposes = they want a different time.
interested = positive but no time chosen. maybe = unsure, later, "not right now but maybe". not_interested = a clear no.
unclear = anything else (out of office, a question you cannot map, someone else answering)."""


def draft_prompt(st: State, kind: str) -> str:
    slots = "\n".join(f"- {s['label']}" for s in st["candidates"])
    why = {"first": "They said they are interested. Offer the times below.",
           "counter": "None of the earlier times worked for them. Offer these new times.",
           "maybe": "They are unsure. Write one light, no-pressure follow-up offering these times.",
           "retry": "The time they picked was taken before it could be booked. Apologise in a few words and offer these."}[kind]
    return f"""{why}
Prospect: {st.get('contact_name')} at {st.get('company')}.
Their last message: <<<{st.get('last_reply', '')[:1500]}>>>
Times (keep them exactly as written):
{slots}

Rules: address them by first name; under 80 words; plain text; list the times one per line; ask them to reply
with the one that suits; say the meeting is {config.MEETING_MINUTES} minutes; no links; never invent facts.
Sign off as "Growth Lead, Sprinto".
Return {{"subject": "Re: {st.get('subject') or 'Sprinto intro'}", "body": "..."}}."""


# --- the graph ---------------------------------------------------------------------------------
class Scheduler:
    def __init__(self, data_dir: Path, llm, calendar: Calendly | None = None):
        self.data_dir, self.llm = data_dir, llm
        self.cal = calendar if calendar is not None else Calendly()
        self.crm_path = data_dir / "crm.json"
        self._lock = threading.RLock()
        data_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(data_dir / "sequence2.sqlite", check_same_thread=False)
        self.graph = self._build().compile(checkpointer=SqliteSaver(conn))

    # nodes -------------------------------------------------------------------------------------
    def classify(self, st: State) -> dict:
        try:
            res = self.llm.json(classify_prompt(st), CLASSIFY_SYSTEM, model=config.MODEL_FAST, max_tokens=400)
        except Exception as e:
            return {"reply_kind": "unclear", "reply_note": f"could not read the reply: {str(e)[:120]}",
                    "log": _ev("reading the reply failed: handing off")}
        kind = res.get("kind") if res.get("kind") in REPLY_KINDS else "unclear"
        offered = {s["start"]: s for s in st.get("times_proposed", [])}
        out = {"reply_kind": kind, "reply_note": str(res.get("note") or "")[:300],
               "asked_times": [t for t in (res.get("asked_times") or []) if isinstance(t, str)][:3],
               "reply_status": {"not_interested": "not_interested", "maybe": "maybe"}.get(kind, "interested")
               if kind != "unclear" else st.get("reply_status", "no_reply")}
        if kind == "confirms":
            if res.get("slot") in offered:
                out["slot"] = offered[res["slot"]]
            else:                                  # "the second one works" but no exact match: a human decides
                out["reply_kind"] = "unclear"
        if out["reply_kind"] in ("counter_proposes", "maybe") and st.get("times_proposed"):
            out["reply_round"] = st.get("reply_round", 0) + 1
            out["calendar_checked"] = False        # a new round needs a fresh look at the calendar
        out["log"] = _ev(f"reply read as {out['reply_kind']}: {out['reply_note']}")
        return out

    def after_classify(self, st: State) -> str:
        k = st["reply_kind"]
        if k == "not_interested":
            return "update_crm"
        if k == "unclear":
            return "hand_off"
        if k == "confirms":
            return "verify_slot"
        if st.get("reply_round", 0) >= config.MAX_ROUNDS:
            return "hand_off"
        return "check_calendar"

    def check_calendar(self, st: State) -> dict:
        try:
            slots = with_retries(self.cal.free_slots) if self.cal.configured else working_hour_slots()
        except (CalendarTimeout, CalendarUnavailable) as e:
            return {"calendar_checked": False, "handoff_reason": f"calendar: {e}", "candidates": [],
                    "log": _ev(f"check_calendar failed ({e}): escalating")}
        free = {s["start"]: s for s in slots}
        for t in st.get("asked_times") or []:      # a time they asked for that is free: book that one
            try:
                want = datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(timezone.utc)
            except ValueError:
                continue
            key = want.isoformat().replace("+00:00", "Z")
            match = free.get(key) or next((s for k, s in free.items()
                                           if datetime.fromisoformat(k.replace("Z", "+00:00")) == want), None)
            if match:
                slot = {**match, "label": label(match["start"])}
                return {"calendar_checked": True, "candidates": [], "slot": slot,
                        "log": _ev(f"the time they asked for is free: {slot['label']}")}
        taken = {s["start"] for s in st.get("times_proposed", [])}
        picked = [{**s, "label": label(s["start"])} for s in spread(slots, taken, config.SLOTS_TO_PROPOSE)]
        if len(picked) < 2:
            return {"calendar_checked": True, "candidates": [], "handoff_reason": "fewer than 2 free slots this week",
                    "log": _ev("not enough free slots: escalating")}
        src = "Calendly" if self.cal.configured else f"working hours {config.WORK_HOURS} {config.TIMEZONE}"
        return {"calendar_checked": True, "candidates": picked, "slot": {},
                "log": _ev(f"check_calendar ({src}): {len(picked)} free slots")}

    def after_calendar(self, st: State) -> str:
        if st.get("slot"):
            return "verify_slot"
        return "draft_proposal" if st.get("candidates") else "hand_off"

    def draft_proposal(self, st: State) -> dict:
        kind = ("retry" if st.get("reply_kind") == "slot_taken" else "maybe" if st.get("reply_kind") == "maybe"
                else "counter" if st.get("times_proposed") else "first")
        try:
            d = self.llm.json(draft_prompt(st, kind), DRAFT_SYSTEM, model=config.MODEL_SMART, max_tokens=700)
            subject, body = str(d["subject"]), str(d["body"])
        except Exception:                          # the model is a convenience here, not a dependency
            first = (st.get("contact_name") or "there").split()[0]
            subject = f"Re: {st.get('subject') or 'Sprinto intro'}"
            body = (f"Hi {first},\n\nThanks for getting back to me. Would any of these work for a "
                    f"{config.MEETING_MINUTES}-minute call?\n\n" + "\n".join(s["label"] for s in st["candidates"])
                    + "\n\nJust reply with the one that suits.\n\nGrowth Lead, Sprinto")
        missing = [s["label"] for s in st["candidates"] if s["label"] not in body]
        if missing:                                # the times are facts: never let the model drop or reword one
            body = body.rstrip() + "\n\n" + "\n".join(missing)
        return {"draft": {"subject": subject, "body": body}, "log": _ev(f"drafted a {kind} proposal")}

    def approve_send(self, st: State) -> dict:
        ans = interrupt({"kind": "approve_send", "draft": st["draft"], "slots": st["candidates"]})
        if ans.get("cancel"):
            return {"handoff_reason": "the Growth Lead chose to handle it", "candidates": [],
                    "log": _ev("proposal not sent: handed off")}
        return {"times_proposed": st.get("times_proposed", []) + st["candidates"], "candidates": [],
                "draft": {"subject": ans.get("subject") or st["draft"]["subject"],
                          "body": ans.get("body") or st["draft"]["body"]},
                "meeting_status": "pending_confirmation", "waiting_since": _now().isoformat(),
                "log": _ev("proposal sent by the Growth Lead: " + ", ".join(s["label"] for s in st["candidates"]))}

    def after_send(self, st: State) -> str:
        return "hand_off" if st.get("handoff_reason") else "await_reply"

    def await_reply(self, st: State) -> dict:
        ans = interrupt({"kind": "await_reply", "since": st.get("waiting_since")})
        if ans.get("silent"):
            return {"handoff_reason": f"no reply in {config.SILENCE_DAYS} working days",
                    "log": _ev("prospect went silent")}
        return {"last_reply": str(ans.get("text") or "")[:8000], "asked_times": [], "slot": {},
                "log": _ev("reply pasted in")}

    def after_wait(self, st: State) -> str:
        return "hand_off" if st.get("handoff_reason") else "classify"

    def verify_slot(self, st: State) -> dict:
        """Re-check the chosen time just before booking: another meeting may have taken it."""
        if not self.cal.configured:
            return {"log": _ev("no Calendly token: the Growth Lead checks the time when booking")}
        try:
            free = {s["start"] for s in with_retries(self.cal.free_slots)}
        except (CalendarTimeout, CalendarUnavailable) as e:
            return {"log": _ev(f"could not re-check the slot ({e}); the Growth Lead checks on booking")}
        if st["slot"]["start"] in free:
            return {"log": _ev("slot still free")}
        return {"reply_kind": "slot_taken", "slot": {}, "reply_round": st.get("reply_round", 0) + 1,
                "calendar_checked": False, "log": _ev("slot was taken in the meantime: proposing again")}

    def after_verify(self, st: State) -> str:
        if st.get("slot"):
            return "approve_booking"
        return "hand_off" if st.get("reply_round", 0) >= config.MAX_ROUNDS else "check_calendar"

    def approve_booking(self, st: State) -> dict:
        slot = {**st["slot"], "label": st["slot"].get("label") or label(st["slot"]["start"])}
        ans = interrupt({"kind": "approve_booking", "slot": slot, "link": booking_link(slot, st),
                         "via": "Calendly" if slot.get("url") else "Google Calendar"})
        if ans.get("taken"):
            return {"reply_kind": "slot_taken", "slot": {}, "reply_round": st.get("reply_round", 0) + 1,
                    "calendar_checked": False, "log": _ev("the Growth Lead found the slot taken: proposing again")}
        return {"slot": slot, "meeting_status": "confirmed", "outcome": "booked",
                "log": _ev(f"meeting booked: {slot['label']}")}

    def after_booking(self, st: State) -> str:
        if st.get("meeting_status") == "confirmed":
            return "update_crm"
        return "hand_off" if st.get("reply_round", 0) >= config.MAX_ROUNDS else "check_calendar"

    def hand_off(self, st: State) -> dict:
        reason = st.get("handoff_reason") or (
            f"{config.MAX_ROUNDS} rounds without a time" if st.get("reply_round", 0) >= config.MAX_ROUNDS
            else f"reply needs a person: {st.get('reply_note') or 'unclear'}")
        return {"outcome": "handed_off", "handoff_reason": reason, "log": _ev(f"handed to the Growth Lead: {reason}")}

    def update_crm(self, st: State) -> dict:
        outcome = st.get("outcome") or ("not_interested" if st.get("reply_kind") == "not_interested" else "handed_off")
        row = {"lead_id": st["lead_id"], "company": st.get("company"), "contact": st.get("contact_name"),
               "email": st.get("contact_email"), "outcome": outcome, "meeting": (st.get("slot") or {}).get("start"),
               "meeting_label": (st.get("slot") or {}).get("label"), "rounds": st.get("reply_round", 0),
               "reason": st.get("handoff_reason"), "logged_at": _now().isoformat(timespec="seconds")}
        try:
            with LOCK:
                rows = json.loads(self.crm_path.read_text()) if self.crm_path.exists() else []
                rows = [r for r in rows if r["lead_id"] != st["lead_id"]] + [row]
                tmp = self.crm_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(rows, indent=1))
                tmp.replace(self.crm_path)
        except OSError as e:                       # retry table: CRM down -> escalate, a human logs it
            return {"outcome": outcome, "crm_logged": False,
                    "handoff_reason": f"CRM write failed ({e}); log it by hand",
                    "log": _ev("update_crm failed: escalating")}
        return {"outcome": outcome, "crm_logged": True, "log": _ev(f"CRM updated: {outcome}")}

    def _build(self) -> StateGraph:
        g = StateGraph(State)
        for name in ("classify", "check_calendar", "draft_proposal", "approve_send", "await_reply",
                     "verify_slot", "approve_booking", "hand_off", "update_crm"):
            g.add_node(name, getattr(self, name))
        g.add_edge(START, "classify")
        g.add_conditional_edges("classify", self.after_classify,
                                ["update_crm", "hand_off", "verify_slot", "check_calendar"])
        g.add_conditional_edges("check_calendar", self.after_calendar, ["verify_slot", "draft_proposal", "hand_off"])
        g.add_edge("draft_proposal", "approve_send")
        g.add_conditional_edges("approve_send", self.after_send, ["await_reply", "hand_off"])
        g.add_conditional_edges("await_reply", self.after_wait, ["classify", "hand_off"])
        g.add_conditional_edges("verify_slot", self.after_verify, ["approve_booking", "check_calendar", "hand_off"])
        g.add_conditional_edges("approve_booking", self.after_booking, ["update_crm", "check_calendar", "hand_off"])
        g.add_edge("hand_off", "update_crm")
        g.add_edge("update_crm", END)
        return g

    # public API --------------------------------------------------------------------------------
    def _cfg(self, lid: str) -> dict:
        return {"configurable": {"thread_id": lid}}

    def pending(self, lid: str) -> dict | None:
        snap = self.graph.get_state(self._cfg(lid))
        for t in snap.tasks:
            for i in t.interrupts:
                return i.value
        return None

    def started(self, lid: str) -> bool:
        return bool(self.graph.get_state(self._cfg(lid)).values)

    def reply(self, lid: str, text: str, lead: dict | None = None, sent: dict | None = None) -> dict:
        """Hand the agent the prospect's latest reply. Starts Sequence 2 on the first one."""
        text = (text or "").strip()
        if not text:
            raise ValueError("paste their reply first")
        with self._lock:
            if not self.started(lid):
                if not lead or not sent:
                    raise ValueError("send the first email (Sequence 1) before scheduling")
                c = lead.get("contact") or {}
                init: State = {"lead_id": lid, "company": lead.get("company"), "contact_name": c.get("name"),
                               "contact_email": sent.get("to") or (lead.get("email") or {}).get("address"),
                               "subject": sent.get("subject") or "", "reply_status": "no_reply",
                               "calendar_checked": False, "times_proposed": [], "reply_round": 0,
                               "meeting_status": "unscheduled", "crm_logged": False, "last_reply": text,
                               "log": _ev("Sequence 2 started from their reply")}
                self.graph.invoke(init, self._cfg(lid))
            else:
                p = self.pending(lid)
                if not p or p["kind"] != "await_reply":
                    raise ValueError("not waiting for a reply right now")
                self.graph.invoke(Command(resume={"text": text}), self._cfg(lid))
            return self.view(lid)

    def resume(self, lid: str, kind: str, answer: dict) -> dict:
        with self._lock:
            p = self.pending(lid)
            if not p or p["kind"] != kind:
                raise ValueError(f"nothing waiting for {kind.replace('_', ' ')}")
            # LangGraph treats an empty resume value as "no resume", so the answer always carries a key
            self.graph.invoke(Command(resume={"ok": True, **answer}), self._cfg(lid))
            return self.view(lid)

    def check_silence(self, now: datetime | None = None) -> list[str]:
        """Hand off every thread that has waited SILENCE_DAYS working days for a reply."""
        now, moved = now or _now(), []
        with self._lock:
            for lid in self.thread_ids():
                p = self.pending(lid)
                if p and p["kind"] == "await_reply" and p.get("since"):
                    if working_days_between(datetime.fromisoformat(p["since"]), now) >= config.SILENCE_DAYS:
                        self.graph.invoke(Command(resume={"silent": True}), self._cfg(lid))
                        moved.append(lid)
        return moved

    def thread_ids(self) -> list[str]:
        seen = []
        for c in self.graph.checkpointer.list(None):
            t = c.config["configurable"]["thread_id"]
            if t not in seen:
                seen.append(t)
        return seen

    def view(self, lid: str) -> dict:
        v = dict(self.graph.get_state(self._cfg(lid)).values)
        v["pending"] = self.pending(lid)
        return v

    def state(self) -> dict:
        try:
            self.check_silence()
        except Exception:
            pass
        return {lid: self.view(lid) for lid in self.thread_ids()}

    def crm(self) -> list:
        return json.loads(self.crm_path.read_text()) if self.crm_path.exists() else []
