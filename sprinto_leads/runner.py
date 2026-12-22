"""A research run started from the dashboard: the same `python -m sprinto_leads run` as in a shell,
as a child process whose printed steps the page shows live. One at a time, a few a day (each one
spends Hunter and model credit), and the list it replaces is kept so it can be brought back."""
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config

ROOT = Path(__file__).resolve().parent.parent
MAX_COMPANIES = 10          # a live run stays about a minute
PER_DAY = int(os.environ.get("LEADS_RUNS_PER_DAY", "8"))
EVALS_PER_DAY = 10


class Runner:
    def __init__(self, data_dir: Path, argv: list[str] | None = None):
        self.data_dir, self.argv = data_dir, argv     # argv: tests replace the pipeline with a stub
        self.lock = threading.Lock()
        self.proc = None
        self.st = {"running": False, "lines": [], "started_at": None, "finished_at": None, "code": None,
                   "companies": None, "days": None}
        self.today: list[str] = []

    def backups(self) -> list[Path]:
        return sorted((self.data_dir / "runs").glob("before-*.json"))

    def status(self) -> dict:
        with self.lock:
            s = dict(self.st, lines=self.st["lines"][-60:])
        s.update(can_restore=bool(self.backups()) and not s["running"], per_day=PER_DAY,
                 left_today=max(0, PER_DAY - self._used_today()))
        if s["started_at"]:
            end = s["finished_at"] or time.time()
            s["elapsed_s"] = round(end - s["started_at"])
        return s

    def _used_today(self) -> int:
        day = datetime.now(timezone.utc).date().isoformat()
        self.today = [d for d in self.today if d == day]
        return len(self.today)

    def start(self, companies: int, days: int) -> dict:
        companies = max(1, min(MAX_COMPANIES, int(companies)))
        days = max(1, min(max(30, config.NEWS_WINDOW_DAYS), int(days)))
        with self.lock:
            if self.st["running"]:
                raise PermissionError("a run is already going")
            if self._used_today() >= PER_DAY:
                raise PermissionError(f"{PER_DAY} runs today already: each one spends Hunter and model credit")
            live = self.data_dir / "leads.json"
            if live.exists():               # what the run will replace, so it can be brought back
                (self.data_dir / "runs").mkdir(parents=True, exist_ok=True)
                shutil.copy2(live, self.data_dir / "runs" / f"before-{datetime.now():%Y%m%d-%H%M%S}.json")
            argv = self.argv or [sys.executable, "-u", "-m", "sprinto_leads", "run", "--max", str(companies),
                                 "--days", str(days), "--out", str(self.data_dir), "--keep"]
            self.proc = subprocess.Popen(argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, bufsize=1, env={**os.environ, "PYTHONUNBUFFERED": "1"})
            self.today.append(datetime.now(timezone.utc).date().isoformat())
            self.st = {"running": True, "lines": [], "started_at": time.time(), "finished_at": None, "code": None,
                       "companies": companies, "days": days}
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        return self.status()

    def _read(self, proc):
        for line in proc.stdout:
            line = config.redact(line.rstrip())
            if line:
                with self.lock:
                    self.st["lines"] = (self.st["lines"] + [line])[-400:]
        code = proc.wait()
        with self.lock:
            self.st.update(running=False, finished_at=time.time(), code=code)

    def merge_back(self) -> str:
        """Once, for a run made before runs added to the list: put the list it replaced back beside it."""
        import json
        from .scoring import keep_previous
        b, live = self.backups(), self.data_dir / "leads.json"
        if not b or not live.exists():
            return "nothing to merge: no earlier list kept in runs/"
        now = json.loads(live.read_text())
        merged = keep_previous(now, max((json.loads(p.read_text()) for p in b), key=lambda r: len(r.get("leads") or [])))
        tmp = live.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, indent=1, default=str))
        os.replace(tmp, live)
        return f"{len(merged['leads'])} companies: {len(now.get('leads') or [])} from the latest run, {merged['kept_previous']} kept from before"

    def restore(self) -> dict:
        with self.lock:
            if self.st["running"]:
                raise PermissionError("wait for the run to finish")
            b = self.backups()
            if not b:
                raise ValueError("no earlier list to bring back")
            tmp = self.data_dir / "leads.json.tmp"
            shutil.copy2(b[-1], tmp)
            os.replace(tmp, self.data_dir / "leads.json")
            b[-1].unlink()
            os.utime(self.data_dir / "leads.json")     # the dashboard reloads when the file changes
        return self.status()


class EvalRunner:
    """The evals started from the dashboard, as a child process: some cases move the clock, which must never
    happen inside the server that answers real replies. One at a time, a few a day (they spend model credit)."""

    def __init__(self, data_dir: Path, argv: list[str] | None = None):
        self.data_dir, self.argv, self.lock = data_dir, argv, threading.Lock()
        self.st = {"running": False, "done": 0, "error": ""}
        self.days: list[str] = []

    def status(self) -> dict:
        import json
        from .evals import CASES
        try:
            rep = json.loads((self.data_dir / "evals.json").read_text())
        except (OSError, ValueError):
            rep = {}
        old = {r["id"]: r for r in rep.get("results") or []}
        keep = ("pass", "got", "not_run", "seconds")
        cases = [{**{k: c[k] for k in ("id", "point", "input", "expected", "assertion", "severity")},
                  "result": {k: old[c["id"]].get(k) for k in keep} if c["id"] in old else None}
                 for c in json.loads(CASES.read_text())]
        with self.lock:
            return {**self.st, "at": rep.get("at"), "cost_usd": rep.get("cost_usd"), "cases": cases}

    def start(self, only: str) -> dict:
        if only not in ("", "failed"):
            raise ValueError("run all the evals, or only the failed ones")
        today = datetime.now(timezone.utc).date().isoformat()
        with self.lock:
            if self.st["running"]:
                raise PermissionError("the evals are already running")
            self.days = [d for d in self.days if d == today]
            if len(self.days) >= EVALS_PER_DAY:
                raise PermissionError(f"{EVALS_PER_DAY} eval runs today already: each one spends model credit")
            argv = self.argv or [sys.executable, "-u", "-m", "sprinto_leads", "evals", "--data", str(self.data_dir)]
            proc = subprocess.Popen(argv + (["--failed"] if only else []), cwd=ROOT, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, bufsize=1, env={**os.environ, "PYTHONUNBUFFERED": "1"})
            self.days.append(today)
            self.st = {"running": True, "done": 0, "error": ""}
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()
        return self.status()

    def _read(self, proc):
        last = ""
        for line in proc.stdout:
            last = config.redact(line.strip()) or last
            if line.startswith(("pass ", "FAIL ", "n/a ")):
                with self.lock:
                    self.st["done"] += 1
        code = proc.wait()
        with self.lock:                    # exit code 1 only means a Critical case failed: the table shows it
            self.st.update(running=False, error=last[:200] if code not in (0, 1) or "Error" in last else "")
