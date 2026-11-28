"""Kula careers boards (careers.kula.ai/{slug}).

The board is a Next.js App Router page. Its server-rendered RSC "flight" payload
(`self.__next_f.push([1, "..."])` scripts) carries the full job list, including each job's
description, so one GET of https://careers.kula.ai/{slug} is enough:

  {"jobs": [{"id", "title", "launch_at", "end_at", "kind", "listed", "on_career_page",
             "ats_job": {"job_description": "$23" | "<p>...", "workplace", "employment_type",
                         "work_type_name", "ats_department": {"name"},
                         "offices": [{"location", "name", "city", "state", "country"}]}}], ...}

Long descriptions are flight text rows ("23:T<hex byte length>,<html>") referenced as "$23".
`launch_at` is the publish time: the job page's JSON-LD uses it verbatim as `datePosted`.
robots.txt disallows /api/ and /*/portal, so the JSON API the browser calls is not used.
The board has no server-side country filter beyond the one page, so no filter is applied.
"""

from __future__ import annotations

import json
import re

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    normalize_employment_type,
    normalize_workplace,
    parse_date,
    parse_location,
)  # fmt: skip
from jobhunt.crawl.polite import PoliteClient

BASE = "https://careers.kula.ai"
_PUSH = re.compile(r"self\.__next_f\.push\((\[.*?\])\)</script>", re.S)
_ROW = re.compile(rb"([0-9a-f]*):")
_REF = re.compile(r"\$([0-9a-f]+)")


def _flight_text(html: str) -> str:
    out = []
    for chunk in _PUSH.findall(html):
        try:
            arr = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        if len(arr) > 1 and isinstance(arr[1], str):
            out.append(arr[1])
    return "".join(out)


def _flight_rows(stream: str) -> dict[str, str]:
    """Split the RSC stream into rows. 'T' rows are length-prefixed (UTF-8 bytes), others
    end at a newline."""
    b = stream.encode()
    rows: dict[str, str] = {}
    p, n = 0, len(b)
    while p < n:
        m = _ROW.match(b, p)
        if not m:
            nl = b.find(b"\n", p)
            if nl < 0:
                break
            p = nl + 1
            continue
        rid, p = m.group(1).decode(), m.end()
        if b[p : p + 1] == b"T":
            comma = b.find(b",", p)
            try:
                length = int(b[p + 1 : comma], 16)
            except ValueError:
                break
            rows[rid] = b[comma + 1 : comma + 1 + length].decode(errors="replace")
            p = comma + 1 + length
        else:
            nl = b.find(b"\n", p)
            nl = n if nl < 0 else nl
            rows[rid] = b[p:nl].decode(errors="replace")
            p = nl + 1
    return rows


def _resolve(value, rows: dict[str, str]):
    """RSC string encoding: '$<hex>' references a row, '$$...' is a literal '$...'."""
    if not isinstance(value, str) or not value.startswith("$"):
        return value
    if value.startswith("$$"):
        return value[1:]
    if (m := _REF.fullmatch(value)) and m[1] in rows:
        return rows[m[1]]
    return None  # "$undefined" and other sentinels


class KulaAdapter:
    name = "kula"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Kula" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        slug = company.board_token.strip("/")
        url = f"{BASE}/{slug}"
        r = await client.get_html(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        stream = _flight_text(r.text)
        start = stream.find('{"jobs":[')
        if start < 0:
            raise AdapterError(f"no jobs payload in the Next.js data of {url}")
        try:
            board, _ = json.JSONDecoder().raw_decode(stream, start)
        except json.JSONDecodeError as e:
            raise AdapterError(f"unparseable jobs payload on {url}: {e}") from e
        rows = _flight_rows(stream)
        hrefs = {
            m[1]: f"{BASE}/{slug}/{m[1]}-{m[2]}"
            for m in re.finditer(r'href="/' + re.escape(slug) + r'/(\d+)-([^"?#/]*)"', r.text)
        }
        depts = {d.get("id"): d for d in board.get("departments") or [] if isinstance(d, dict)}
        out = []
        for j in board.get("jobs") or []:
            if j.get("listed") is False or j.get("on_career_page") is False:
                continue
            j = dict(j)
            ats = dict(j.get("ats_job") or {})
            ats["job_description"] = _resolve(ats.get("job_description"), rows)
            j["ats_job"] = ats
            # Root -> leaf names from the board's department tree (parent_id links).
            path, cur, seen = [], depts.get((ats.get("ats_department") or {}).get("id")), set()
            while cur and cur.get("id") not in seen:
                seen.add(cur.get("id"))
                path.append(cur.get("name"))
                cur = depts.get(cur.get("parent_id"))
            j["department_path"] = [clean(x) for x in reversed(path) if clean(x)]
            jid = str(j["id"])
            job_url = hrefs.get(jid) or f"{BASE}/{slug}/{jid}"
            out.append(RawJob(source_id=jid, source_url=job_url, listing=j))
        self.last_note = f"{len(out)} jobs on {url} (no server-side country filter)"
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        j = raw.listing
        ats = j.get("ats_job") or {}
        offices = [o for o in ats.get("offices") or [] if isinstance(o, dict)]
        # As the job page shows them: "Bengaluru, Karnataka, India", "New Delhi (Remote)".
        loc_strs = [
            (clean(o.get("location")) or clean(o.get("name")) or "")
            + (" (Remote)" if o.get("remote") is True else "")
            for o in offices
        ]
        loc_raw = "; ".join(dict.fromkeys(x for x in loc_strs if x)) or None
        loc = parse_location(loc_raw, normalize_workplace(ats.get("workplace")))
        first = offices[0] if offices else {}
        if first.get("location"):  # structured parts of the first office win over parsing
            loc.city = clean(first.get("city")) or loc.city
            loc.state = clean(first.get("state")) or loc.state
            loc.country = clean(first.get("country")) or loc.country
        html = ats.get("job_description") if isinstance(ats.get("job_description"), str) else None
        # Leaf department as team, its parent as department (the job page shows the parent).
        path = j.get("department_path") or []
        leaf = clean((ats.get("ats_department") or {}).get("name"))
        if len(path) >= 2:
            dept, team = path[-2], path[-1]
        else:
            dept, team = (path[-1] if path else leaf), None
        return Job(
            job_id=raw.source_id,
            company_name=company.name,
            role_title=clean(j.get("title")),
            department=dept,
            team=team,
            posted_date=parse_date(j.get("launch_at")),
            posted_date_raw=clean(j.get("launch_at")),
            closing_date=parse_date(j.get("end_at")),
            closing_date_raw=clean(j.get("end_at")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(
                ats.get("work_type_name") or ats.get("employment_type")
            ),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="Kula",
            source_url=raw.source_url,
        )
