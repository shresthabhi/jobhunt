"""Split companies into N scrape batches so a day's scraping is spread out.

Companies are grouped by job platform and dealt round-robin into batches, so companies sharing
one host (Workday, Darwinbox, Zoho...) land in different batches instead of hitting that host
together. Assignment is deterministic for a given company list; adding a company can shift a
few others to a neighbouring batch.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from jobhunt.adapters.runner import company_ref

if TYPE_CHECKING:
    from jobhunt.models import Company


def assign(companies: list[Company], n: int) -> dict[str, int]:
    """company name -> batch index in [0, n)."""
    if n <= 1:
        return {c.name: 0 for c in companies}
    groups: dict[str, list[str]] = defaultdict(list)
    for c in companies:
        groups[(company_ref(c).platform or "").lower()].append(c.name)
    out: dict[str, int] = {}
    i = 0  # continue the deal across groups so batch sizes stay within one of each other
    for platform in sorted(groups):
        for name in sorted(groups[platform]):
            out[name] = i % n
            i += 1
    return out


def select(companies: list[Company], index: int, n: int) -> list[Company]:
    a = assign(companies, n)
    return [c for c in companies if a[c.name] == index]


def parse(spec: str) -> tuple[int, int]:
    """'3/9' -> (2, 9): batches are numbered from 1 for people, from 0 in code."""
    i, n = (int(x) for x in spec.split("/"))
    if not 1 <= i <= n:
        raise ValueError(f"batch {spec}: expected 1..{n}")
    return i - 1, n


def label(index: int, n: int) -> str:
    return f"batch {index + 1}/{n}"
