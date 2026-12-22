"""Rebuild a data directory from a running dashboard's /api/state, to move to another host without
touching the old one. Brings the run (every lead with its evidence), the drafts and the review
records with their lessons. Leaves behind the Gmail and HubSpot connections and the reply
conversations, and puts test emails back to approved, as "Reset this test" does."""
import json
import os
import urllib.request
from pathlib import Path

UNSENT = ("sent", "reply_status", "inbox", "gmail_seen", "bounced", "to")


def is_test(email: str, tests: list[str]) -> bool:
    e = (email or "").strip().lower()
    return bool(e) and any(e == t or (t.startswith("@") and e.endswith(t)) for t in tests)


def build(state: dict) -> tuple[dict, list[str]]:
    run = state.get("run") or {}
    if run.get("demo") or state.get("read_only") or not run.get("leads"):
        raise ValueError("that dashboard shows the fictional demo, not a real run")
    tests = [t.strip().lower() for t in state.get("test_emails") or [] if t.strip()]
    drafts, reset = json.loads(json.dumps(state.get("drafts") or {})), []
    for lid, d in drafts.items():
        if d.get("status") == "sent" and is_test((d.get("sent") or {}).get("to"), tests):
            d["status"] = d.pop("approved_as", "approved")
            for k in UNSENT:
                d.pop(k, None)
            reset.append(lid)
    fb = {k: v for k, v in (state.get("feedback") or {}).items() if k != "store"}
    fb.setdefault("version", 0), fb.setdefault("records", []), fb.setdefault("lessons", [])
    return {"drafts.json": drafts, "feedback.json": fb, "autopilot.json": {"on": bool(state.get("autopilot"))},
            "leads.json": run}, reset          # leads.json last: a running dashboard reloads when it changes


def fetch(url: str) -> dict:
    req = urllib.request.Request(url.rstrip("/") + "/api/state", headers={"User-Agent": "sprinto-leads-import"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())


def write(data_dir: Path, files: dict, force: bool = False):
    data_dir.mkdir(parents=True, exist_ok=True)
    if (data_dir / "leads.json").exists() and not force:
        raise SystemExit(f"{data_dir / 'leads.json'} already exists: nothing imported (add --force to replace it)")
    for name, obj in files.items():
        tmp = data_dir / (name + ".tmp")
        tmp.write_text(json.dumps(obj, indent=1, default=str))
        os.replace(tmp, data_dir / name)


def main(url: str, data_dir: Path, force: bool = False):
    files, reset = build(fetch(url))
    write(data_dir, files, force)
    fb = files["feedback.json"]
    print(f"imported {len(files['leads.json']['leads'])} leads, {len(files['drafts.json'])} drafts, "
          f"{len(fb['records'])} reviews and {len(fb['lessons'])} lessons; "
          f"{len(reset)} test emails put back to approved")
