"""Live scrape progress: the scrape process writes a JSON snapshot every second
(data/scrape/live/run_{id}.json); the API reads it. Runs started before live snapshots existed
(or whose snapshot is missing) are reconstructed from data/scrape/scrape.log, which has every
finished company but nothing about companies still in flight.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from jobhunt.crawl import progress
from jobhunt.settings import get_settings

RUNNING_PHASES = ("starting", "scraping", "saving")
STALE_AFTER_S = 30  # a running snapshot not refreshed for this long = process gone


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def live_dir() -> Path:
    return get_settings().data_dir / "scrape" / "live"


def snapshot_path(run_id: int) -> Path:
    return live_dir() / f"run_{run_id}.json"


class LiveProgress:
    """Owned by the scrape process. Mutated in place by the runner and by crawl.progress hooks."""

    def __init__(
        self,
        run_id: int,
        *,
        trigger: str,
        scope: str | None,
        concurrency: int,
        total: int,
        done: list[dict] | None = None,
    ):
        """`done`: companies finished by an earlier process of the same run (when resuming)."""
        self.path = snapshot_path(run_id)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.state: dict = {
            "run_id": run_id,
            "pid": os.getpid(),
            "command": " ".join(["python -m jobhunt.scrape", *sys.argv[1:]]),
            "trigger": trigger,
            "scope": scope,
            "concurrency": concurrency,
            "phase": "starting",
            "phase_detail": None,
            "started_at": _now(),
            "updated_at": _now(),
            "finished_at": None,
            "total": total,
            "running": {},  # company -> live entry
            "done": list(done or []),  # finished companies, in finish order
            "resumed": bool(done),
        }
        self._stop = asyncio.Event()

    def phase(self, name: str, detail: str | None = None) -> None:
        self.state["phase"], self.state["phase_detail"] = name, detail
        self.flush()

    def start(self, company: str, adapter: str | None, platform: str | None) -> dict:
        entry = {
            "company": company,
            "adapter": adapter,
            "platform": platform,
            "started_at": _now(),
            "stage": "fetching job list",
            "requests": 0,
            "cache_hits": 0,
            "last_url": None,
            "last_status": None,
            "last_request_at": None,
            "activity": None,
            "activity_at": None,
        }
        self.state["running"][company] = entry
        progress.CURRENT.set(entry)
        return entry

    def finish(self, row: dict) -> None:
        entry = self.state["running"].pop(row["company_name"], None) or {}
        row.setdefault("requests", entry.get("requests"))  # also saved to company_runs
        self.state["done"].append(
            {
                "company": row["company_name"],
                "adapter": row.get("adapter"),
                "platform": row.get("detected_platform"),
                "status": row["status"],
                "jobs": row.get("jobs_returned"),
                "new": row.get("new"),
                "updated": row.get("updated"),
                "unchanged": row.get("unchanged"),
                "reactivated": row.get("reactivated"),
                "closed": row.get("closed"),
                "closing_skipped": row.get("closing_skipped"),
                "error": (row.get("error") or "")[:300] or None,
                "note": (row.get("note") or "")[:300] or None,
                "duration_s": row.get("duration_s"),
                "requests": entry.get("requests"),
                "finished_at": _now(),
            }
        )

    def flush(self) -> None:
        self.state["updated_at"] = _now()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, default=str, indent=1, ensure_ascii=False))
        tmp.replace(self.path)  # atomic: readers never see a half-written file

    async def run_flusher(self) -> None:
        while not self._stop.is_set():
            self.flush()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=1.0)

    def stop(self, phase: str) -> None:
        self.state["phase"] = phase
        self.state["finished_at"] = _now()
        self._stop.set()
        self.flush()


# ---------------------------------------------------------------- reading (API side)


def read_snapshot(run_id: int) -> dict | None:
    p = snapshot_path(run_id)
    if not p.exists():
        return None
    try:
        state = json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    state["source"] = "live"
    if state.get("phase") in RUNNING_PHASES:
        age = (datetime.now(UTC) - datetime.fromisoformat(state["updated_at"])).total_seconds()
        state["stale"] = age > STALE_AFTER_S
    else:
        state["stale"] = False
    return state


_LINE = re.compile(
    r"^(?P<ts>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ INFO jobhunt\.scrape: \[(?P<i>\d+)/(?P<n>\d+)\] "
    r"(?P<name>.{34}) (?P<adapter>\S+)\s+(?P<status>\S+)\s*(?P<rest>.*)$"
)
_OK = re.compile(r"(\d+) jobs \(\+(\d+) new, -(\d+) closed\)")


def from_log(
    run_id: int, run_started_at: datetime, run_finished_at: datetime | None = None
) -> dict | None:
    """Rebuild finished companies for a run from scrape.log (no in-flight details).
    Lines are matched to the run by time (log times are local; run times are naive UTC)."""
    log = get_settings().data_dir / "scrape" / "scrape.log"
    if not log.exists():
        return None
    lo = run_started_at.replace(tzinfo=UTC)
    hi = run_finished_at.replace(tzinfo=UTC) if run_finished_at else None
    lines = []
    for line in log.read_text(errors="replace").splitlines():
        m = _LINE.match(line)
        if not m:
            continue
        ts = datetime.strptime(m["ts"], "%Y-%m-%d %H:%M:%S").astimezone()
        if ts >= lo.replace(microsecond=0) and (hi is None or ts <= hi):
            lines.append(line)
    done, total = [], None
    for line in lines:
        m = _LINE.match(line)
        if not m:
            continue
        total = int(m["n"])
        rest = m["rest"].strip()
        ok = _OK.search(rest) if m["status"] == "OK" else None
        done.append(
            {
                "company": m["name"].strip(),
                "adapter": None if m["adapter"] == "-" else m["adapter"],
                "status": m["status"],
                "jobs": int(ok[1]) if ok else None,
                "new": int(ok[2]) if ok else None,
                "closed": int(ok[3]) if ok else None,
                "updated": None,
                "unchanged": None,
                "error": None if ok else (rest or None),
                # log timestamps are this machine's local time
                "finished_at": datetime.strptime(m["ts"], "%Y-%m-%d %H:%M:%S")
                .astimezone()
                .isoformat(),
            }
        )
    if not done:
        return None
    return {
        "run_id": run_id,
        "source": "log",
        "total": total,
        "running": {},
        "done": done,
        "started_at": run_started_at.isoformat(),
    }
