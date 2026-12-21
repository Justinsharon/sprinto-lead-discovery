"""The reply watcher: reads the Gmail thread of every email sent from the dashboard and hands each new
reply from the prospect to the scheduling agent (Sequence 2), so nobody has to paste it in.

The agent still only drafts: anything it wants to send waits for the Growth Lead's click."""
from datetime import datetime, timezone

from .feedback import LOCK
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
        msgs = gmail.thread(tid)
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
        if scheduler.started(lid):
            p = scheduler.pending(lid)
            if not p or p.get("kind") != "await_reply":
                return n               # the agent is waiting on the Growth Lead; try again next pass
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
