"""Config-driven adapter for careers pages that are only a server-rendered HTML table.

custom_configs/{slug}.yaml with `type: table` (see README_configs.md). Each configured field is
read from the column whose header text matches exactly; if any configured header is missing the
run fails (the layout changed) rather than reading the wrong column. Only what the table shows
is stored: no description or dates unless the table has such columns.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    fallback_job_id,
    normalize_employment_type,
    parse_experience,
    parse_location,
)  # fmt: skip
from jobhunt.adapters.custom_json import load_config
from jobhunt.crawl.polite import PoliteClient


def _cell_text(node) -> str | None:
    return clean(re.sub(r"\s+", " ", node.text(separator=" ", strip=True)))


class HtmlTableAdapter:
    name = "html_table"
    priority = 5  # after platform adapters

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return load_config(company.slug, "table") is not None

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        cfg = load_config(company.slug, "table")
        if cfg is None:
            raise AdapterError(f"no custom_configs/{company.slug}.yaml")
        url = cfg["list_url"]
        r = await client.get_html(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        table = HTMLParser(r.text).css_first(cfg["table"])
        if table is None:
            raise AdapterError(f"table {cfg['table']!r} not found on {url}")
        headers = [_cell_text(th) or "" for th in table.css("thead th")]
        if not headers:  # no <thead>: first row holds the headers
            first = table.css_first("tr")
            headers = [_cell_text(c) or "" for c in first.css("th, td")] if first else []
        wanted = dict(cfg["columns"])
        if link_col := cfg.get("apply_link_column"):
            wanted["_apply"] = link_col
        idx = {}
        for field, header in wanted.items():
            if header not in headers:
                raise AdapterError(f"column {header!r} not in table headers {headers} on {url}")
            idx[field] = headers.index(header)
        out = []
        for tr in table.css("tbody tr") or table.css("tr")[1:]:
            cells = tr.css("td")
            if len(cells) < len(headers):
                continue  # spacer / message rows ("no openings")
            row = {f: _cell_text(cells[i]) for f, i in idx.items() if f != "_apply"}
            if "_apply" in idx:
                a = cells[idx["_apply"]].css_first("a[href]")
                row["apply_url"] = urljoin(url, a.attributes["href"]) if a else None
            out.append(RawJob(source_id=row.get("job_id"), source_url=url, listing=row))
        self.last_note = f"{len(out)} rows in {cfg['table']} on {url}"
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        cfg = load_config(company.slug, "table") or {}
        row = raw.listing
        loc_raw = row.get("location")
        loc_text = loc_raw
        if loc_raw and cfg.get("location_strip"):  # e.g. internal office codes "(CHN_001)"
            loc_text = re.sub(cfg["location_strip"], "", loc_raw)
        loc = parse_location(loc_text)
        loc.raw = loc_raw
        exp_raw, lo, hi = None, None, None
        if exp := row.get("experience"):
            exp_raw, lo, hi = parse_experience(f"{exp} experience")
            exp_raw = exp_raw or exp
        return Job(
            job_id=raw.source_id or fallback_job_id(company.name, row.get("role_title")),
            company_name=company.name,
            role_title=row.get("role_title"),
            department=row.get("department"),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(row.get("employment_type")),
            experience_raw=exp_raw,
            experience_min_years=lo,
            experience_max_years=hi,
            apply_url=row.get("apply_url"),
            source_platform=cfg.get("source_platform", "Own site (HTML table)"),
            source_url=raw.source_url,
        )
