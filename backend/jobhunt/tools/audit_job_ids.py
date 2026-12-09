"""Audit stored job IDs for collisions and instability (concepts_brief.md, fix 8a gate, step 4).

Skipping detail requests for "already stored" jobs is only safe when a job's ID is unique,
stable, and known before the detail page is fetched. This read-only audit flags, per adapter
and company:

Collision risks (exit code 1 if any):
  year_in_url     ID is a year taken from the URL path (generic_browser's first-4+-digits rule
                  on /careers/2026/12345-x gives '2026' to every job)
  hash_shared_url fallback hash ID ('h' + 16 hex) while the company's jobs share one URL: the
                  hash input is title|location (html_cards), so two openings with the same title
                  and city collapse into one row, and a title edit gives a new ID
  label_id        ID is title text, a label, or a card position ('Senior Data Analyst',
                  'SiteVisit', '3-section'): changes or gets reused when the page changes
  dup_rows        one posting stored twice under two ID formats, both still active (same URL,
                  one ID is the other's suffix, e.g. '3776' and 'R26_3776')

Blocks the skip, not a collision:
  id_from_detail  generic_browser ID not found in the URL: it comes from the detail page, so
                  it is unknown at listing time; the skip would need to key on the URL instead

Informational:
  rekeyed_closed  as dup_rows, but the old-format row is already closed: an ID-rule change
                  that the "close missing jobs" rule has since cleaned up
  churn_risky     same company + title + location reappeared under a new ID within 3 days,
                  limited to the risky ID shapes above (plain ATS reposts look the same and
                  are not counted)
  hash_ids        all fallback hash IDs

    uv run python -m jobhunt.tools.audit_job_ids [--db PATH] [--adapter TAG ...] [--examples N]
"""

from __future__ import annotations

import argparse
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

HASH_ID = re.compile(r"^h[0-9a-f]{16}$")
NUM = re.compile(r"\d{4,}")
YEAR = re.compile(r"^(19|20)\d\d$")
POSITIONAL = re.compile(r"^\d{1,3}-(section|card|item|row|job)$", re.I)
SLUG = re.compile(r"^[a-z]+(?:[-_][a-z0-9]+)+$")  # 'lead-analyst-market-research'
CAMEL_WORDS = re.compile(r"^(?:[A-Z][a-z]{2,}){2,}$")  # 'StrategicAccounts'; not 'HeShRcGl'

CHURN_DAYS = 3
COLLISION_CHECKS = ("year_in_url", "hash_shared_url", "label_id", "dup_rows")
REPORT_ORDER = (*COLLISION_CHECKS, "id_from_detail", "rekeyed_closed", "churn_risky", "hash_ids")


def _db_path(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    from jobhunt.settings import get_settings

    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        raise SystemExit("audit reads SQLite only; pass --db")
    return Path(url.removeprefix("sqlite:///"))


def _ts(v: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(v) if v else None
    except ValueError:
        return None


def _label_like(jid: str) -> bool:
    """Title text, a title slug, a label or a card position, but not a random ATS token."""
    j = jid.strip()
    slug = SLUG.match(j) and not NUM.search(j)  # "job-opening-18878" carries a real number
    return bool(POSITIONAL.match(j) or slug or CAMEL_WORDS.match(j)) or " " in j


def audit(db: Path, adapters: set[str] | None, examples: int) -> int:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = con.execute(
        """select c.adapter_tag, j.company_name, j.job_id, j.source_url, j.role_title,
                  j.location_raw, j.first_seen_at, j.last_seen_at, j.is_active
           from jobs j join companies c on c.id = j.company_id"""
    ).fetchall()
    con.close()
    if adapters:
        rows = [r for r in rows if r[0] in adapters]

    hits: dict[str, Counter] = defaultdict(Counter)
    ex: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    totals: Counter = Counter()
    by_url: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    by_title: dict[tuple[str, str, str, str], list[tuple]] = defaultdict(list)
    risky: set[tuple[str, str]] = set()  # (company, job_id) with a risky ID shape
    is_active = {(r[1], r[2]): bool(r[8]) for r in rows}

    def hit(check: str, tag: str, co: str, sample: str) -> None:
        hits[check][(tag, co)] += 1
        if len(ex[(check, tag, co)]) < examples:
            ex[(check, tag, co)].append(sample)

    for tag, co, jid, url, *_ in rows:
        if url:
            by_url[(tag, co, url)].append(jid)
    shared = {k for k, ids in by_url.items() if len(ids) > 1}

    for tag, co, jid, url, title, loc, first, last, active in rows:
        jid = jid or ""
        totals[(tag, co)] += 1
        nums = NUM.findall(urlsplit(url or "").path)
        if nums and jid == nums[0] and YEAR.match(jid) and len(nums) > 1:
            hit("year_in_url", tag, co, f"{jid}  <- {url}")
            risky.add((co, jid))
        if HASH_ID.match(jid):
            hit("hash_ids", tag, co, f"{jid}  {title!r} @ {loc!r}")
            risky.add((co, jid))
            if (tag, co, url) in shared:
                hit("hash_shared_url", tag, co, f"{jid}  {title!r} @ {loc!r}")
        elif _label_like(jid):
            hit("label_id", tag, co, f"{jid!r}  {title!r}")
            risky.add((co, jid))
        elif tag == "generic_browser" and url and jid not in url:
            hit("id_from_detail", tag, co, f"{jid}  {url}")
        if title:
            key = (tag, co, title.strip().lower(), (loc or "").strip().lower())
            by_title[key].append((jid, _ts(first), _ts(last), active))

    for (tag, co, url), ids in by_url.items():
        for a in ids:
            for b in ids:
                if a != b and len(a) >= 3 and b.endswith(a) and not b[-len(a) - 1].isalnum():
                    both = is_active[(co, a)] and is_active[(co, b)]
                    hit("dup_rows" if both else "rekeyed_closed", tag, co, f"{a} + {b}  {url}")

    for (tag, co, title, _), group in by_title.items():
        if len(group) < 2:
            continue
        for jid_old, _, last_old, act_old in group:
            if act_old or not last_old or (co, jid_old) not in risky:
                continue
            for jid_new, first_new, _, _ in group:
                if (
                    jid_new != jid_old
                    and first_new
                    and abs((first_new - last_old).days) <= CHURN_DAYS
                ):
                    hit("churn_risky", tag, co, f"{jid_old} -> {jid_new}  {title!r}")
                    break

    flagged = 0
    for check in REPORT_ORDER:
        found = hits.get(check)
        n = sum(found.values()) if found else 0
        print(f"\n== {check}: {n} jobs")
        if check in COLLISION_CHECKS:
            flagged += n
        for (tag, co), k in (found or Counter()).most_common():
            print(f"  {tag:16} {co[:44]:44} {k:6} / {totals[(tag, co)]}")
            for s in ex[(check, tag, co)]:
                print(f"      {s[:140]}")
    print(f"\n{flagged} jobs flagged by collision checks ({', '.join(COLLISION_CHECKS)})")
    return 1 if flagged else 0


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--db")
    ap.add_argument("--adapter", action="append", help="limit to these adapter tags")
    ap.add_argument("--examples", type=int, default=2)
    a = ap.parse_args()
    raise SystemExit(audit(_db_path(a.db), set(a.adapter or []) or None, a.examples))


if __name__ == "__main__":
    main()
