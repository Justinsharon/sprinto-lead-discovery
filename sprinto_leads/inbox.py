"""The reply watcher: reads the Gmail thread of every email sent from the dashboard and hands each new
reply from the prospect to the scheduling agent (Sequence 2), so nobody has to paste it in.

The agent still only drafts: anything it wants to send waits for the Growth Lead's click."""
from datetime import datetime, timezone

from .feedback import LOCK
from .gmail import GmailError
from .review import REPLY_STATUS


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def last_message_id(d: dict) -> str | None:
    """What a reply in this thread should point at: their latest message, else ours."""
    for m in reversed(d.get("inbox") or []):
        if m.get("message_id"):
            return m["message_id"]
    return (d.get("sent") or {}).get("message_id")


def check(gmail, reviewer, scheduler, log=print) -> dict:
    """One pass over every thread sent through Gmail. Returns counts for the dashboard."""
    me = (gmail.email or "").lower()
    found = fed = 0
    threads = [(lid, (d.get("sent") or {}).get("thread_id")) for lid, d in list(reviewer.book.data.items())
               if d.get("status") == "sent" and (d.get("sent") or {}).get("thread_id")]
    for lid, tid in threads:
        try:
            msgs = gmail.thread(tid)
        except GmailError as e:
            if "answered 404" not in str(e):
                raise
            continue                   # sent from a mailbox connected earlier: must not stop the other threads
        with LOCK:
            d = reviewer.book.data[lid]
            seen = set(d.get("gmail_seen") or [])
            for m in msgs:
                if m["id"] in seen:
                    continue
                seen.add(m["id"])
                if m["from"] == me:
                    continue           # our own email, or a proposal sent from the dashboard
                d.setdefault("inbox", []).append({
                    "id": m["id"], "at": _iso(m["at"]), "from": m["from"], "from_name": m["from_name"],
                    "text": m["text"], "message_id": m["message_id"], "bounce": m["bounce"], "fed": False})
                found += 1
                if m["bounce"]:
                    d["bounced"] = True
            d["gmail_seen"] = sorted(seen)
            reviewer.book.save()
        fed += feed(lid, reviewer, scheduler, log)
    return {"threads": len(threads), "new_replies": found, "fed": fed}


def feed(lid: str, reviewer, scheduler, log=print) -> int:
    """Hand unread replies to the agent, oldest first, while it is ready to listen."""
    n = 0
    while True:
        with LOCK:
            d = reviewer.book.data[lid]
            item = next((m for m in d.get("inbox") or [] if not m["fed"] and not m["bounce"] and m["text"]), None)
            sent = {"to": (d.get("sent") or {}).get("to"), "subject": (d.get("final") or {}).get("subject"),
                    "body": (d.get("final") or {}).get("body")}
        if not item:
            return n
        if not scheduler.takes_reply(lid):
            return n                   # the agent is waiting on the Growth Lead, or a person owns the thread
        try:
            v = scheduler.reply(lid, item["text"], reviewer.lead(lid), sent)
        except ValueError as e:
            log(f"reply for {lid} not handed over: {e}")
            return n
        with LOCK:
            item["fed"] = True
            reviewer.book.save()
        if v.get("reply_status") in REPLY_STATUS and v["reply_status"] != "no_reply":
            reviewer.set_reply(lid, v["reply_status"])
        n += 1


def booked_at(view: dict) -> float | None:
    for e in reversed(view.get("log") or []):
        if e.get("msg", "").startswith(("meeting booked on the calendar", "meeting moved on the calendar")):
            return datetime.fromisoformat(e["at"]).timestamp()
    return None


def check_invite_bounces(gmail, scheduler, seen_path, log=print) -> list[str]:
    """A bounced calendar invite arrives as a delivery failure in its own thread. Match it to a booked
    call (the guest's address, and the company's name when several calls share one address) and abort."""
    import json
    booked = {lid: v for lid, v in scheduler.state().items()
              if v.get("outcome") == "booked" and (v.get("booking") or {}).get("event_id") and not v.get("pending")}
    if not booked:
        return []
    try:
        seen = set(json.loads(seen_path.read_text()))
    except (OSError, ValueError):
        seen = set()
    since = min(t for t in (booked_at(v) for v in booked.values()) if t) if any(booked_at(v) for v in booked.values()) else None
    if since is None:
        return []
    hit = []
    for b in gmail.bounces(since - 60):
        if b["id"] in seen:
            continue
        seen.add(b["id"])
        text = (b["subject"] + "\n" + b["text"]).lower()
        for lid, v in booked.items():
            email = (v.get("contact_email") or "").lower()
            shared = sum(1 for x in booked.values() if (x.get("contact_email") or "").lower() == email) > 1
            company = (v.get("company") or "").lower()
            t0 = booked_at(v) or 0
            if email and email in text and b["at"] >= t0 - 60 and (not shared or (company and company in text)):
                scheduler.invite_bounced(lid, f"delivery to {email} failed")
                log(f"invite for {lid} bounced: booking aborted")
                hit.append(lid)
                break
    seen_path.write_text(json.dumps(sorted(seen)))
    return hit
