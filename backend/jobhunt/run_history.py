"""Per-company scrape history (company_runs table).

    uv run python -m jobhunt.run_history      # backfill runs that have no company_runs rows yet

checkpoint.record_company() records every attempted company as soon as it finishes. Runs without rows (older runs, or runs
whose process was started before this code existed) are filled from, in order of preference:
  1. the live snapshot data/scrape/live/run_{id}.json  -> status, jobs, duration, requests
  2. data/scrape/scrape.log                              -> status and jobs only; duration NULL
Nothing is estimated: a value the source didn't record stays NULL. NO_ADAPTER rows are skipped
(the company wasn't attempted). A run still in progress is skipped until it finishes or its
snapshot goes stale (process gone).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobhunt import live
from jobhunt.db import SessionLocal
from jobhunt.models import Company, CompanyRun, ScrapeRun
from jobhunt.util import utcnow

log = logging.getLogger("jobhunt.run_history")
ATTEMPTED = ("OK", "FAILED", "BLOCKED")


def _naive_utc(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def rows_from_results(run_id: int, results: list[dict]) -> list[CompanyRun]:
    """scrape.run_company() result dicts -> CompanyRun rows (the live path)."""
    out = []
    for r in results:
        if r["status"] not in ATTEMPTED or r.get("company_id") is None:
            continue
        started = _naive_utc(r.get("checked_at"))
        dur = r.get("duration_s")
        out.append(CompanyRun(
            run_id=run_id, company_id=r["company_id"], company_name=r["company_name"],
            adapter=r.get("adapter"), platform=r.get("detected_platform"), status=r["status"],
            jobs=r.get("jobs_returned"), jobs_new=r.get("new"), jobs_closed=r.get("closed"),
            complete=r.get("complete"), jobs_continuing=r.get("continuing"),
            jobs_reactivated=r.get("reactivated"), jobs_updated=r.get("updated"),
            jobs_listing_only=r.get("listing_only"), closing_skipped=r.get("closing_skipped"),
            duration_s=dur, requests=r.get("requests"), error=(r.get("error") or None) and r["error"][:500],
            started_at=started,
            finished_at=(started + timedelta(seconds=dur) if started and dur is not None
                         else started) or utcnow(),
            source="run",
        ))  # fmt: skip
    return out


def _resolve(name: str, ids: dict[str, int]) -> int | None:
    if name in ids:
        return ids[name]
    # scrape.log pads/truncates names to 34 characters
    hits = [cid for full, cid in ids.items() if full[:34].strip() == name]
    return hits[0] if len(hits) == 1 else None


def _rows_from_done(
    run_id: int, done: list[dict], ids: dict[str, int], source: str
) -> list[CompanyRun]:
    out, seen = [], set()
    for d in done:
        if d.get("status") not in ATTEMPTED:
            continue
        cid = _resolve(d["company"], ids)
        if cid is None or cid in seen:
            continue
        seen.add(cid)
        finished = _naive_utc(d.get("finished_at"))
        if finished is None:
            continue
        dur = d.get("duration_s")
        out.append(CompanyRun(
            run_id=run_id, company_id=cid, company_name=d["company"] if d["company"] in ids else
            next(n for n, i in ids.items() if i == cid),
            adapter=d.get("adapter"), platform=d.get("platform"), status=d["status"],
            jobs=d.get("jobs"), jobs_new=d.get("new"), jobs_closed=d.get("closed"),
            duration_s=dur, requests=d.get("requests"), error=(d.get("error") or None) and d["error"][:500],
            started_at=finished - timedelta(seconds=dur) if dur is not None else None,
            finished_at=finished, source=source,
        ))  # fmt: skip
    return out


def backfill(session: Session) -> dict[int, int]:
    """Fill company_runs for every finished scrape run that has none. Returns {run_id: rows}."""
    have = set(session.scalars(select(CompanyRun.run_id).distinct()))
    ids = dict(session.execute(select(Company.name, Company.id)).all())
    added: dict[int, int] = {}
    runs = session.scalars(
        select(ScrapeRun).where(ScrapeRun.kind == "scrape").order_by(ScrapeRun.id)
    )
    for run in runs:
        if run.id in have:
            continue
        snap = live.read_snapshot(run.id)
        if run.status == "running" and not (snap and snap.get("stale")):
            continue  # still going; its own save() (or a later backfill) records it
        if snap and snap.get("done"):
            rows = _rows_from_done(run.id, snap["done"], ids, "snapshot")
        else:
            state = live.from_log(run.id, run.started_at, run.finished_at)
            rows = _rows_from_done(run.id, state["done"], ids, "log") if state else []
        session.add_all(rows)
        added[run.id] = len(rows)
    session.commit()
    return added


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with SessionLocal() as s:
        added = backfill(s)
    for run_id, n in added.items():
        log.info("run %d: %d company rows", run_id, n)
    log.info("backfilled %d runs, %d rows", len(added), sum(added.values()))


if __name__ == "__main__":
    main()
