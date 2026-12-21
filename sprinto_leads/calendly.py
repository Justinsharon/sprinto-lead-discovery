"""Free slots from the Growth Lead's Calendly. Read-only: it lists availability and the booking
link for each slot. Booking itself happens on Calendly's own page, by a person."""
import time
from datetime import datetime, timedelta, timezone

import requests

from . import config


class CalendarUnavailable(Exception):
    """Permanent: no token, or Calendly refused it. Escalate, don't retry."""


class CalendarTimeout(Exception):
    """Transient: timeout or a 5xx. Worth retrying."""


class Calendly:
    def __init__(self, token: str | None = None):
        self.token = token if token is not None else config.CALENDLY_TOKEN
        self._event = None

    @property
    def configured(self) -> bool:
        return bool(self.token)

    def _get(self, path: str, **params) -> dict:
        try:
            r = requests.get(config.CALENDLY_URL + path, params=params, timeout=20,
                             headers={"Authorization": f"Bearer {self.token}"})
        except requests.RequestException as e:
            raise CalendarTimeout(f"Calendly unreachable: {type(e).__name__}") from None
        if r.status_code in (401, 403):
            raise CalendarUnavailable(f"Calendly refused the token ({r.status_code})")
        if r.status_code >= 500 or r.status_code == 429:
            raise CalendarTimeout(f"Calendly answered {r.status_code}")
        if not r.ok:
            raise CalendarUnavailable(f"Calendly answered {r.status_code}: {r.text[:200]}")
        return r.json()

    def event_type(self) -> dict:
        if self._event:
            return self._event
        if config.CALENDLY_EVENT_TYPE:
            self._event = self._get("/event_types/" + config.CALENDLY_EVENT_TYPE.rsplit("/", 1)[-1])["resource"]
            return self._event
        me = self._get("/users/me")["resource"]["uri"]
        types = self._get("/event_types", user=me, active="true")["collection"]
        if not types:
            raise CalendarUnavailable("no active event type on this Calendly account")
        self._event = types[0]
        return self._event

    def free_slots(self, days: int = 7) -> list[dict]:
        """Available start times over the next `days` (Calendly allows 7 per call), each with its booking link."""
        if not self.configured:
            raise CalendarUnavailable("no Calendly token")
        et = self.event_type()
        start = datetime.now(timezone.utc) + timedelta(hours=1)
        res = self._get("/event_type_available_times", event_type=et["uri"],
                        start_time=start.strftime("%Y-%m-%dT%H:%M:%S.000000Z"),
                        end_time=(start + timedelta(days=min(days, 7)) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S.000000Z"))
        return [{"start": s["start_time"], "url": s.get("scheduling_url") or et.get("scheduling_url")}
                for s in res.get("collection", []) if s.get("status", "available") == "available"]


def with_retries(fn, tries: int | None = None, wait: float = 1.0):
    """The retry table's row for check_calendar: retry a transient failure, re-raise a permanent one."""
    tries = tries or config.CALENDAR_RETRIES
    for i in range(tries):
        try:
            return fn()
        except CalendarTimeout:
            if i == tries - 1:
                raise
            time.sleep(wait * (i + 1))
