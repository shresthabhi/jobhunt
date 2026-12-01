"""Rebuild per-company durations for scrape runs that only exist in scrape.log.

    uv run python -m jobhunt.tools.retime_log_runs RUN_ID:CONCURRENCY ... [--check RUN_ID:C] [--dry-run]

Runs from before live snapshots (17-27) have company_runs rows from scrape.log with no duration.
scrape.log does record when each company FINISHED (ms precision), and the runner starts
companies in name order through a FIFO semaphore of `--concurrency` slots, so start times
follow exactly:
    company k (0-based, name order) starts at the run start if k < C,
    otherwise when the (k-C+1)-th company finished (log line [k-C+1/n]).
duration = finish - start, minus any time the Mac was asleep in between (`pmset -g log`;
the scraper's own timer is monotonic and also stops during sleep).

`--check RUN:C` compares the reconstruction with a run that has real durations in its live
snapshot (2026-11-29: run 53, 294/300 within 1 s; run 30, 27/27 within 1 s). Rows are updated
with source='log_timed'.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from jobhunt.db import SessionLocal
from jobhunt.live import snapshot_path
from jobhunt.models import Company, CompanyRun, ScrapeRun
from jobhunt.settings import get_settings

LINE = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3}) INFO jobhunt\.scrape: \[(\d+)/(\d+)\] (.{34}) "
)


def sleep_intervals() -> list[tuple[datetime, datetime]]:
    """(asleep_from, awake_at) in UTC from macOS power management; [] elsewhere."""
    try:
        out = subprocess.run(
            ["pmset", "-g", "log"], capture_output=True, text=True, timeout=60
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    res, start = [], None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        kind = parts[3]
        if kind not in ("Sleep", "Wake", "DarkWake") or (len(parts) > 4 and parts[4] == "Requests"):
            continue
        try:
            ts = datetime.strptime(" ".join(parts[:3]), "%Y-%m-%d %H:%M:%S %z").astimezone(UTC)
        except ValueError:
            continue
        if kind == "Sleep":
            start = start or ts
        elif start is not None:
            res.append((start, ts))
            start = None
    return res


def _asleep(a: datetime, b: datetime, sleeps) -> float:
    return sum(max(0.0, (min(b, s1) - max(a, s0)).total_seconds()) for s0, s1 in sleeps)


def reconstruct(run: ScrapeRun, concurrency: int, names: list[str], sleeps) -> dict[str, tuple]:
    """company -> (start_utc, finish_utc, awake seconds)."""
    t0 = run.started_at.replace(tzinfo=UTC)
    t1 = (run.finished_at or datetime.now(UTC).replace(tzinfo=None)).replace(tzinfo=UTC)
    ev = []
    log = get_settings().data_dir / "scrape" / "scrape.log"
    for line in log.read_text(errors="replace").splitlines():
        m = LINE.match(line)
        if not m:
            continue
        ts = datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S").astimezone(UTC)
        ts = ts.replace(microsecond=int(m[2]) * 1000)
        if t0.replace(microsecond=0) <= ts <= t1 + timedelta(seconds=1):
            ev.append((int(m[3]), int(m[4]), m[5].strip(), ts))
    if not ev:
        return {}
    n = Counter(e[1] for e in ev).most_common(1)[0][0]  # drop overlapping smaller runs
    ev = sorted(e for e in ev if e[1] == n)
    if [e[0] for e in ev] != list(range(1, len(ev) + 1)):
        raise SystemExit(f"run {run.id}: log counter has gaps; can't reconstruct")
    finish: dict[str, datetime] = {}
    for _, _, short, ts in ev:
        hits = [x for x in names if x[:34].strip() == short]
        if len(hits) != 1:
            raise SystemExit(f"run {run.id}: can't map log name {short!r} to one company")
        finish[hits[0]] = ts
    # name order of the run's companies: the whole table for full runs (also when aborted),
    # otherwise exactly the companies that finished
    order = names if n == len(names) else sorted(finish)
    ftimes = [e[3] for e in ev]
    out = {}
    for k, name in enumerate(order):
        if name not in finish:
            continue
        start = t0 if k < concurrency else ftimes[k - concurrency]
        wall = (finish[name] - start).total_seconds()
        out[name] = (start, finish[name], max(0.0, wall - _asleep(start, finish[name], sleeps)))
    return out


def _pair(v: str) -> tuple[int, int]:
    a, b = v.split(":")
    return int(a), int(b)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("runs", nargs="*", type=_pair, help="RUN_ID:CONCURRENCY")
    ap.add_argument("--check", type=_pair, action="append", default=[])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    sleeps = sleep_intervals()
    with SessionLocal() as s:
        names = sorted(s.scalars(select(Company.name)))
        for run_id, c in args.check:
            rec = reconstruct(s.get(ScrapeRun, run_id), c, names, sleeps)
            snap = json.loads(snapshot_path(run_id).read_text())
            diffs = sorted(
                ((abs(rec[d["company"]][2] - d["duration_s"]), d["company"], d["duration_s"],
                  round(rec[d["company"]][2], 1))
                 for d in snap["done"] if d.get("duration_s") is not None and d["company"] in rec),
                reverse=True,
            )  # fmt: skip
            ok = sum(x[0] <= 1 for x in diffs)
            print(f"check run {run_id} C={c}: {ok}/{len(diffs)} within 1 s; worst: {diffs[:3]}")
        for run_id, c in args.runs:
            run = s.get(ScrapeRun, run_id)
            rec = reconstruct(run, c, names, sleeps)
            rows = list(s.scalars(select(CompanyRun).where(CompanyRun.run_id == run_id)))
            n = 0
            for row in rows:
                if row.company_name in rec and row.source in ("log", "log_timed"):
                    start, fin, dur = rec[row.company_name]
                    row.started_at = start.replace(tzinfo=None)
                    row.finished_at = fin.replace(tzinfo=None)
                    row.duration_s = round(dur, 1)
                    row.source = "log_timed"
                    n += 1
            print(f"run {run_id} C={c}: {n}/{len(rows)} rows timed")
        if args.dry_run:
            s.rollback()
        else:
            s.commit()


if __name__ == "__main__":
    main()
