"""Move the data to another host: the data directory as one .tar.gz, minus what belongs to the old
accounts. Used once, through GET /api/export with LEADS_EXPORT_TOKEN; see deploy/gcp/README.md."""
import io
import json
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path

from .feedback import LOCK

SKIP = {"gmail.json", "hubspot.json"}   # the old Gmail sign-in, and record ids in the old HubSpot portal


def _add_bytes(tar, name: str, data: bytes):
    info = tarfile.TarInfo(name)
    info.size, info.mtime, info.mode = len(data), int(time.time()), 0o600
    tar.addfile(info, io.BytesIO(data))


def export_data(data_dir: Path, store) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar, tempfile.TemporaryDirectory() as tmp:
        for p in sorted(Path(data_dir).rglob("*")):
            if p.is_symlink() or not p.is_file() or p.name in SKIP or p.suffix == ".tmp" \
                    or p.name.startswith(("feedback.json", "sequence2.sqlite")):
                continue
            tar.add(p, arcname=p.relative_to(data_dir).as_posix())
        db = Path(data_dir) / "sequence2.sqlite"
        if db.exists():                     # a consistent copy, even while the agent is writing to it
            copy = Path(tmp) / "copy.sqlite"
            src, dst = sqlite3.connect(db), sqlite3.connect(copy)
            src.backup(dst)
            src.close(), dst.close()
            tar.add(copy, arcname="sequence2.sqlite")
        with LOCK:                          # the lessons as the server holds them (Postgres or the file)
            _add_bytes(tar, "feedback.json", json.dumps(store.data, indent=1).encode())
    return buf.getvalue()
