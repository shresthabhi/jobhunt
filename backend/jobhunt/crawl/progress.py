"""Live progress of the company being scraped in the current asyncio task.

The scrape runner puts a dict for each company into `CURRENT` (a ContextVar, so concurrent
companies never mix); the HTTP client and rate limiter report into it. Outside a scrape
(discovery, tests) CURRENT is None and every call here is a no-op.
"""

from __future__ import annotations

from contextvars import ContextVar
from datetime import UTC, datetime

CURRENT: ContextVar[dict | None] = ContextVar("scrape_progress", default=None)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def note(activity: str) -> None:
    """A notable event for this company: a back-off, a retry, a stage change."""
    e = CURRENT.get()
    if e is not None:
        e["activity"] = activity
        e["activity_at"] = _now()


def stage(name: str) -> None:
    e = CURRENT.get()
    if e is not None:
        e["stage"] = name
        e["activity"] = None


def request_sent(url: str) -> None:
    """Called each time a request actually goes out (HTTP or browser navigation)."""
    e = CURRENT.get()
    if e is not None:
        e["requests"] = e.get("requests", 0) + 1
        e["last_url"] = url[:300]
        e["last_request_at"] = _now()


def response(url: str, status: int | None, cached: bool = False) -> None:
    e = CURRENT.get()
    if e is None:
        return
    if cached:
        e["cache_hits"] = e.get("cache_hits", 0) + 1
        e["last_url"] = url[:300]
    e["last_status"] = status
