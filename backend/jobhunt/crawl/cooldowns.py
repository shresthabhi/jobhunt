"""Host cooldowns that outlive a scrape run: data/scrape/host_cooldowns.json.

When a host answers 429/503, the limiter pauses it for the current run (polite.DomainLimiter) and
also records "don't contact before T" here, at least `crawl.host_cooldown_minutes` (default 30)
ahead. The scheduler (planner.py) skips companies on a cooling host instead of spending each
company's retries on it; a manual scrape still runs them.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timedelta

from jobhunt.settings import get_settings, load_user_config
from jobhunt.util import utcnow

log = logging.getLogger(__name__)
DEFAULT_MINUTES = 30


def _path():
    return get_settings().data_dir / "scrape" / "host_cooldowns.json"


def key(url: str) -> str:
    from jobhunt.crawl.polite import throttle_key  # late: polite imports this module

    return throttle_key(url)


def _load() -> dict[str, str]:
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}


def _save(d: dict[str, str]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=1, sort_keys=True)
    os.replace(tmp, p)  # atomic: the API process may read it at the same time


def minutes() -> float:
    return float(((load_user_config() or {}).get("crawl") or {}).get("host_cooldown_minutes")
                 or DEFAULT_MINUTES)  # fmt: skip


def record(url: str, pause_s: float, now: datetime | None = None) -> None:
    """The host behind `url` asked us to slow down: keep away for max(pause, cooldown)."""
    now = now or utcnow()
    until = now + timedelta(seconds=max(pause_s, minutes() * 60))
    try:
        d = _load()
        k = key(url)
        if k not in d or datetime.fromisoformat(d[k]) < until:
            d[k] = until.isoformat(timespec="seconds")
            _save(d)
    except OSError:
        log.exception("could not record host cooldown for %s", url)


def active(now: datetime | None = None) -> dict[str, datetime]:
    """{host key: cooling until (naive UTC)} for cooldowns that have not expired."""
    now = now or utcnow()
    out = {}
    for k, v in _load().items():
        try:
            t = datetime.fromisoformat(v)
        except ValueError:
            continue
        if t > now:
            out[k] = t
    return out
