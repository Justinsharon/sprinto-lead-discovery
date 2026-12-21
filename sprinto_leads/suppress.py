"""The do-not-contact list: people who asked not to be emailed. Checked before every send, by code."""
import json
from datetime import datetime, timezone
from pathlib import Path

from .feedback import LOCK


class Suppression:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "suppressed.json"

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def add(self, email: str, lead_id: str = ""):
        if not email:
            return
        with LOCK:
            d = self._load()
            d[email.strip().lower()] = {"lead_id": lead_id, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            self.path.write_text(json.dumps(d, indent=1))

    def has(self, email: str) -> bool:
        return (email or "").strip().lower() in self._load()

    def all(self) -> dict:
        return self._load()
