"""Load the input CSV into the companies table (idempotent; never overwrites live findings)."""

import csv
import sys

from sqlalchemy import select

from jobhunt.db import SessionLocal
from jobhunt.models import Company
from jobhunt.settings import get_settings
from jobhunt.util import slugify


def _clean(v: str | None) -> str | None:
    v = (v or "").strip()
    return v or None


def seed_companies(csv_path=None) -> tuple[int, int]:
    csv_path = csv_path or get_settings().input_csv
    created = updated = 0
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    with SessionLocal() as s:
        existing = {c.name: c for c in s.scalars(select(Company))}
        used_slugs = {c.slug for c in existing.values()}
        for row in rows:
            name = row["company_name"].strip()
            c = existing.get(name)
            if c is None:
                slug = base = slugify(name)
                i = 2
                while slug in used_slugs:
                    slug, i = f"{base}-{i}", i + 1
                used_slugs.add(slug)
                c = Company(name=name, slug=slug)
                s.add(c)
                created += 1
            else:
                updated += 1
            c.sector = _clean(row.get("sector"))
            c.technology_focus = _clean(row.get("technology_focus"))
            c.website = _clean(row.get("website"))
            c.careers_url = c.careers_url or _clean(row.get("careers_url"))
            c.csv_platform = _clean(row.get("ats_platform"))
            c.csv_board_token = _clean(row.get("ats_board_token"))
            c.csv_api_endpoint = _clean(row.get("api_endpoint"))
            c.csv_verification_status = _clean(row.get("verification_status"))
            c.csv_confidence = _clean(row.get("confidence"))
            c.csv_notes = _clean(row.get("notes"))
        s.commit()
    return created, updated


if __name__ == "__main__":
    created, updated = seed_companies(sys.argv[1] if len(sys.argv) > 1 else None)
    print(f"companies: {created} created, {updated} updated")
