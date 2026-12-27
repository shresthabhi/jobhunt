"""Config-driven adapter for companies with their own JSON jobs API.

One YAML file per company in adapters/custom_configs/{slug}.yaml (type: json). Mapping is
explicit: a field is only filled if the config names the source key, and dates are only parsed
with the format the config declares (iso / human / epoch_ms / epoch_s). See README_configs.md.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import date
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin

import httpx
import yaml
from selectolax.lexbor import LexborHTMLParser

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    fallback_job_id,
    html_to_text,
    normalize_employment_type,
    normalize_workplace,
    parse_date,
    parse_experience,
    parse_human_date,
    parse_location,
    parse_salary_text,
)  # fmt: skip
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed

CONFIG_DIR = Path(__file__).parent / "custom_configs"
PAGE_GUARD = 1000
_PLACEHOLDERS = {"NA", "N/A", "N.A.", "-", "--", "TBD", "NULL", "NONE"}


def load_config(slug: str, kind: str) -> dict | None:
    p = CONFIG_DIR / f"{slug}.yaml"
    if not p.exists():
        return None
    cfg = yaml.safe_load(p.read_text()) or {}
    return cfg if cfg.get("type") == kind else None


def get_path(obj: Any, path: str | None) -> Any:
    """Dotted path with [n] indexes and [*] (map over list). Missing -> None."""
    if not path:
        return None
    cur = [obj]
    multi = False
    for part in re.findall(r"[^.\[\]]+|\[\*\]|\[\d+\]", path):
        nxt = []
        for c in cur:
            if part == "[*]":
                multi = True
                if isinstance(c, list):
                    nxt.extend(c)
            elif part.startswith("["):
                i = int(part[1:-1])
                if isinstance(c, list) and len(c) > i:
                    nxt.append(c[i])
            elif isinstance(c, dict) and part in c:
                nxt.append(c[part])
        cur = nxt
    if multi:
        return [x for x in cur if x not in (None, "")] or None
    return cur[0] if cur else None


def as_text(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, list):
        parts = [as_text(x) for x in v]
        return "; ".join(dict.fromkeys(p for p in parts if p)) or None
    if isinstance(v, dict):
        for k in ("rendered", "name", "label", "valueLabel", "title", "value", "city"):
            if v.get(k):
                return as_text(v[k])
        return None
    return clean(v)


def as_number(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _months_to_years(v: Any) -> float | None:
    months = as_number(v)
    return None if months is None else round(months / 12, 1)


def parse_with(fmt: str | None, value: Any):
    if value in (None, ""):
        return None
    match fmt:
        case "epoch_ms":
            return parse_date(value, epoch_ms=True)
        case "epoch_s":
            try:
                return parse_date(float(value) * 1000, epoch_ms=True)
            except (TypeError, ValueError):
                return None
        case "human":
            return parse_human_date(str(value))
        case _:
            return parse_date(value)


def _fill_html(item: dict, template: str) -> str | None:
    """HTML such as "<p>Recruiter: {contact.name}</p>" filled with an item's plain-text values;
    None when one of them is missing. A list becomes bullets."""

    def html(value: Any) -> str | None:
        if isinstance(value, list):
            points = [escape(t) for t in map(as_text, value) if t]
            return f"<ul>{''.join(f'<li>{p}</li>' for p in points)}</ul>" if points else None
        text = as_text(value)
        return escape(text) if text else None

    vals = {p: html(get_path(item, p)) for p in re.findall(r"\{([\w.]+)\}", template)}
    if any(v is None for v in vals.values()):
        return None
    return re.sub(r"\{([\w.]+)\}", lambda m: vals[m[1]], template)


def _fill(template: Any, values: dict) -> Any:
    if isinstance(template, str):
        if (match := re.fullmatch(r"\{(\w+)\}", template)) and match[1] in values:
            return values[match[1]]
        return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m[1], m[0])), template)
    if isinstance(template, dict):
        return {k: _fill(v, values) for k, v in template.items()}
    if isinstance(template, list):
        return [_fill(v, values) for v in template]
    return template


class CustomJsonAdapter:
    name = "custom_json"
    priority = 5  # after platform adapters

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return load_config(company.slug, "json") is not None

    def minimum_timeout_seconds(self, company: CompanyRef) -> int:
        cfg = load_config(company.slug, "json") or {}
        return int(cfg.get("minimum_timeout_seconds", 0))

    async def _request(self, client: PoliteClient, req: dict, values: dict):
        method = req.get("method", "GET").upper()
        url = _fill(req["url"], values)
        headers = dict(req.get("headers") or {})
        if method == "GET":
            return await client.get(url, headers=headers or None)
        if "json" in req:
            return await client.post(
                url, json_body=_fill(req["json"], values), headers=headers or None
            )
        # form-encoded bodies go through httpx directly via PoliteClient.request(form=...)
        return await client.request(
            "POST", url, form=_fill(req.get("form") or {}, values), headers=headers or None
        )

    async def _embedded(self, client: PoliteClient, emb: dict, values: dict) -> Any:
        """JSON embedded in a server-rendered page: the value right after `marker`.

        next_rsc: the page is a Next.js app-router page whose data sits in escaped
        self.__next_f.push([1,"..."]) string chunks; decode and join them first."""
        url = _fill(emb["url"], values)
        page = await client.get_html(url)
        if page.status_code != 200:
            raise AdapterError(f"HTTP {page.status_code} from {url}")
        text = page.text
        if emb.get("unescape") == "angular_state":  # Angular TransferState: &q; = ", &a; = & ...
            for k, v in (("&q;", '"'), ("&s;", "'"), ("&l;", "<"), ("&g;", ">"), ("&a;", "&")):
                text = text.replace(k, v)
        if emb.get("next_rsc"):
            chunks = re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', text)
            text = "".join(json.loads(c) for c in chunks)
        i = text.find(emb["marker"])
        if i < 0:
            raise AdapterError(f"marker {emb['marker']!r} not found on {url}")
        try:
            value, _ = json.JSONDecoder().raw_decode(text, i + len(emb["marker"]))
        except json.JSONDecodeError as e:
            raise AdapterError(
                f"embedded JSON after {emb['marker']!r} did not parse on {url}"
            ) from e
        return value

    async def _category_jobs(self, client: PoliteClient, cfg: dict) -> list[RawJob]:
        """Read each public category and reconcile the unique jobs to the board total."""
        source = cfg["categories"]
        page = await client.get_html(source["url"])
        if page.status_code != 200:
            raise AdapterError(f"HTTP {page.status_code} from {page.url}")
        nodes = LexborHTMLParser(page.text).css(source["selector"])
        categories = dict.fromkeys(
            category for node in nodes if (category := node.attributes.get(source["attribute"]))
        )
        if not categories:
            raise AdapterError(f"no job categories found on {page.url}")
        jobs: dict[str, RawJob] = {}
        totals = set()
        self.partial = False

        async def collect(request: dict, values: dict, *, require_count: bool) -> None:
            r = await self._request(client, request, values)
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {r.url}")
            data = r.json()
            batch = get_path(data, cfg["items_path"])
            total = get_path(data, source.get("total_path"))
            count = get_path(data, source.get("count_path"))
            if batch is None and count == 0:
                batch = []
            if not isinstance(batch, list) or (
                source.get("total_path") and not isinstance(total, int)
            ):
                raise AdapterError(f"unexpected job category payload from {r.url}")
            if total is not None:
                totals.add(total)
            if require_count and source.get("count_path") and count != len(batch):
                self.partial = True
            for item in batch:
                jid = as_text(get_path(item, cfg["fields"]["job_id"]))
                if not jid:
                    raise AdapterError(f"missing requisition ID from {r.url}")
                jobs.setdefault(jid, RawJob(source_id=jid, source_url=None, listing=item))

        for category in categories:
            value = (source.get("values") or {}).get(category, category)
            await collect(cfg["request"], {"category": quote(value, safe="")}, require_count=True)
        supplement_error = None
        for request in source.get("supplement_requests", []):
            if len(totals) != 1 or len(jobs) >= next(iter(totals)):
                break
            # A supplemental filter can cap its page. The board total still has to reconcile.
            try:
                await collect(request, {}, require_count=False)
            except (AdapterError, RobotsDisallowed, httpx.TransportError, ValueError) as exc:
                supplement_error = str(exc)
                break
        self.partial |= bool(source.get("total_path") and totals != {len(jobs)})
        self.last_note = f"{len(jobs)} jobs across {len(categories)} categories"
        if source.get("total_path"):
            self.last_note += (
                f" (incomplete listing, source totals {sorted(totals)})"
                if self.partial
                else f" ({len(jobs)} advertised)"
            )
        if supplement_error:
            self.last_note += f"; supplemental listing failed: {supplement_error}"
        if selection := cfg.get("item_filter"):
            return [
                job
                for job in jobs.values()
                if get_path(job.listing, selection["path"]) == selection["equals"]
            ]
        return list(jobs.values())

    async def _details(
        self,
        client: PoliteClient,
        det: dict,
        items: list[dict],
        skip: Callable[[dict], bool] = lambda item: False,
        posted: Callable[[dict], date | None] | None = None,
    ) -> list[bool]:
        """Per-job detail request (e.g. the full description): the response's `item_path` value is
        stored on the item as `_detail`, so fields can map `_detail.<key>`. A failed detail call
        leaves `_detail` unset (those fields stay null) and is counted in the note. Items for
        which `skip(item)` is true (description already stored) get no request; the returned
        list says, per item, whether it was skipped.

        With `css` (`{name: selector}`) the job page is HTML: `_detail.<name>` is the inner HTML of
        every match, in page order. With `json_css` the page carries its data as JSON in that element
        (e.g. Next.js): `item_path` is read from it. Once the site asks us to slow down, the rest of the pages are
        left for the next run: stopping keeps the job list, a time-out would lose it."""
        failed = 0
        selectors, json_css = det.get("css"), det.get("json_css")
        whole_url = re.fullmatch(r"\{([\w.]+)\}", det["url"])  # the item holds the full address
        skipped = [skip(it) for it in items]
        wanted = [it for it, s in zip(items, skipped, strict=True) if not s]
        if posted:  # newest first, so stopping early leaves out the oldest; undated ones last
            wanted.sort(key=lambda it: posted(it) or date.min, reverse=True)
        for i, it in enumerate(wanted):
            progress.stage(f"fetching job details {i + 1}/{len(wanted)}")
            vals = {p: as_text(get_path(it, p)) for p in re.findall(r"\{([\w.]+)\}", det["url"])}
            if any(v is None for v in vals.values()):
                failed += 1
                continue
            url = (
                vals[whole_url[1]]
                if whole_url
                else re.sub(r"\{([\w.]+)\}", lambda m, v=vals: quote(v[m[1]], safe=""), det["url"])
            )
            if selectors or json_css:
                try:
                    r = await client.get_html(url, detail=True, retry_on_throttle=False)
                except httpx.TransportError:  # one page that won't load must not end the run
                    failed += 1
                    continue
                if r.status_code in (429, 503) or r.challenged:
                    failed += len(wanted) - i
                    break
                if r.status_code != 200:
                    failed += 1
                    continue
                page = LexborHTMLParser(r.text)
                if json_css:
                    node = page.css_first(json_css)
                    try:
                        body = json.loads(node.text()) if node is not None else None
                    except json.JSONDecodeError:
                        body = None
                    it["_detail"] = get_path(body, det.get("item_path")) if body else None
                    failed += it["_detail"] is None
                    continue
                it["_detail"] = {
                    name: "\n".join(n.inner_html for n in page.css(css)) or None
                    for name, css in selectors.items()
                }
                continue
            r = await client.get(url, detail=True)
            try:
                body = r.json() if r.status_code == 200 else None
            except json.JSONDecodeError:
                body = None
            if body is None:
                failed += 1
                continue
            it["_detail"] = get_path(body, det["item_path"]) if det.get("item_path") else body
        self.detail_failed = failed
        return skipped

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        cfg = load_config(company.slug, "json")
        if cfg is None:
            raise AdapterError(f"no custom_configs/{company.slug}.yaml")
        if cfg.get("categories"):
            return await self._category_jobs(client, cfg)
        emb = cfg.get("embedded")
        values: dict[str, Any] = {}
        if pre := cfg.get("prefetch"):
            page = await client.get_html(pre["url"])
            m = re.search(pre["regex"], page.text)
            if not m:
                raise AdapterError(f"prefetch pattern not found on {pre['url']}")
            values[pre["name"]] = m[1]
        pag = cfg.get("pagination") or {}
        kind = pag.get("kind")
        size = int(pag.get("size", 0) or 0)
        start = int(pag.get("start", 1 if kind == "page" else 0))
        total_path = pag.get("total_path")
        count_id_path = pag.get("count_id_path")
        max_pages = PAGE_GUARD  # stops on an empty page / total; guard against endless paging
        items: list[dict] = []
        total = None
        id_key = (cfg.get("fields") or {}).get("job_id")
        id_rx = re.compile(cfg["job_id_regex"]) if cfg.get("job_id_regex") else None

        def job_id(item: dict) -> str | None:
            jid = as_text(get_path(item, id_key))
            if jid and id_rx:
                match = id_rx.search(jid)
                return match[1] if match else None
            return jid

        seen_ids: set[str] = set()
        counted_ids: set[str] = set()
        collected = 0
        self.partial = bool(kind)  # cleared below once paging ends on a natural stop
        for i in range(max_pages if kind else 1):
            values["page"] = start + i
            values["offset"] = start + i * size
            if emb:
                data = await self._embedded(client, emb, values)
            else:
                r = await self._request(client, cfg["request"], values)
                if r.status_code != 200:
                    raise AdapterError(f"HTTP {r.status_code} from {r.url}")
                try:
                    data = r.json()
                except json.JSONDecodeError as e:
                    raise AdapterError(f"non-JSON response from {r.url}") from e
            batch = get_path(data, cfg["items_path"]) if cfg["items_path"] != "$" else data
            if cfg.get("items_as_text") and isinstance(batch, str):  # Workline: list sent as text
                try:
                    batch = json.loads(batch)
                except json.JSONDecodeError as e:
                    raise AdapterError(f"items_path {cfg['items_path']!r} is not JSON text") from e
            if isinstance(batch, dict) and cfg.get("items_are_dict_values"):
                key = cfg.get("group_items_key")  # e.g. {"Sales": {"jobs": [...]}}
                groups = [
                    (v.get(key) if key and isinstance(v, dict) else v) for v in batch.values()
                ]
                batch = [x for v in groups for x in (v if isinstance(v, list) else [v]) if x]
            if not isinstance(batch, list):
                raise AdapterError(f"items_path {cfg['items_path']!r} is not a list")
            if total_path:
                reported = get_path(data, total_path)
                if reported is not None:
                    total = max(total or 0, int(reported))
            before = collected
            for item in batch:
                if count_id_path:
                    count_id = as_text(get_path(item, count_id_path))
                    if not count_id:
                        raise AdapterError(f"missing source record ID at {count_id_path!r}")
                    counted_ids.add(count_id)
                jid = job_id(item) if kind else None
                if jid and jid in seen_ids:
                    continue
                if jid:
                    seen_ids.add(jid)
                items.append(item)
            collected = len(counted_ids) if count_id_path else len(items)
            if not kind or (total is not None and collected >= total):
                self.partial = False
                break
            if not batch or (size and len(batch) < size):
                self.partial = bool(total_path)
                break
            if collected == before:  # listing repeated the previous page
                break
        self.detail_failed = 0
        if selection := cfg.get("item_filter"):
            items = [
                item for item in items if get_path(item, selection["path"]) == selection["equals"]
            ]
        skipped = [False] * len(items)
        if det := cfg.get("detail"):
            path = (cfg.get("fields") or {}).get("posted_date")
            fmt = (cfg.get("date_formats") or {}).get("posted_date")
            in_list = isinstance(path, str) and not path.startswith("_detail")
            skipped = await self._details(
                client,
                det,
                items,
                lambda item: job_id(item) in company.known_ids,
                (lambda item: parse_with(fmt, as_text(get_path(item, path)))) if in_list else None,
            )
        # personal data in the feed or the detail: gone before the raw record is stored
        for item in items:
            for path in cfg.get("drop_fields") or []:
                *parents, name = path.split(".")
                holder = get_path(item, ".".join(parents)) if parents else item
                if isinstance(holder, dict):
                    holder.pop(name, None)
        self.last_note = (
            f"{len(items)} items"
            + (f" from {collected} source records" if count_id_path or selection else "")
            + (f" (source total {total})" if total is not None else "")
            + (", incomplete listing" if self.partial else "")
            + (f"; {self.detail_failed} detail requests failed" if self.detail_failed else "")
        )
        # A skipped item has no `_detail`: listing_only makes storage keep the fields that came
        # from the detail endpoint instead of overwriting them with nulls.
        return [
            RawJob(source_id=job_id(item), source_url=None, listing=item, listing_only=known)
            for item, known in zip(items, skipped, strict=True)
        ]

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        cfg = load_config(company.slug, "json") or {}
        f = cfg.get("fields") or {}
        fmt = cfg.get("date_formats") or {}
        it = raw.listing

        def g(key: str) -> Any:
            spec = f.get(key)
            if isinstance(spec, dict):
                encoded = get_path(it, spec["json"])
                try:
                    return get_path(json.loads(encoded), spec["path"]) if encoded else None
                except (TypeError, ValueError):
                    return None
            return get_path(it, spec)

        base = cfg.get("base_url") or company.careers_url or ""
        tmpl = cfg.get("templates") or {}

        def url_of(key: str) -> str | None:
            if key in tmpl:  # e.g. "https://x.com/jobs/{id}" with {dotted.path} placeholders
                vals = {p: as_text(get_path(it, p)) for p in re.findall(r"\{([\w.]+)\}", tmpl[key])}
                if any(v is None for v in vals.values()):
                    return None
                return re.sub(r"\{([\w.]+)\}", lambda m: vals[m[1]], tmpl[key])
            v = as_text(g(key))
            return urljoin(base, v) if v else None

        dpath = f.get("description_html")
        if isinstance(dpath, list):  # description split over several fields: join in order
            parts = [_fill_html(it, p) if "{" in p else as_text(get_path(it, p)) for p in dpath]
            html = "\n".join(p for p in parts if p) or None
        else:
            html = as_text(g("description_html"))
        if html and html.strip().upper() in _PLACEHOLDERS:
            html = None  # "NA" / "N/A" / "-": the source has no description
        text = as_text(g("description_text")) or html_to_text(html)
        if text and text.strip().upper() in _PLACEHOLDERS:
            text = None
        lpath = f.get("location")
        if isinstance(lpath, list):  # location split over fields (city, state, ...): join in order
            loc_text = ", ".join(dict.fromkeys(
                p for p in (as_text(get_path(it, x)) for x in lpath) if p)) or None  # fmt: skip
        else:
            loc_text = as_text(g("location"))
        loc = parse_location(loc_text, normalize_workplace(as_text(g("workplace_type"))))
        loc.country = loc.country or as_text(g("country"))
        loc.city = loc.city or as_text(g("city"))
        loc.state = loc.state or as_text(g("state"))
        if cfg.get("default_country") and loc.country is None and cfg.get("default_country_reason"):
            loc.country = cfg["default_country"]
        exp_raw, lo, hi = None, None, None
        if f.get("experience_min") or f.get("experience_max"):
            years = [g("experience_min"), g("experience_max")]
            if cfg.get("experience_unit") == "months":
                years = [_months_to_years(m) for m in years]
            if cfg.get("experience_zero_is_blank") and not any(as_number(y) for y in years):
                years = [None, None]
            exp_raw, lo, hi = parse_experience(structured=tuple(years))
        elif exp_text := as_text(g("experience")):
            if re.fullmatch(r"\d+(\.\d+)?", exp_text):
                exp_raw = exp_text  # bare number: min vs exact is not stated -> raw only
            else:
                exp_raw, lo, hi = parse_experience(f"{exp_text} experience")
                exp_raw = exp_raw or exp_text
        elif f.get("experience_in_text"):
            # only an explicit "N-M years ... experience" phrase in that text; nothing otherwise
            exp_raw, lo, hi = parse_experience(as_text(g("experience_in_text")))
        sal = parse_salary_text(as_text(g("salary_raw")))
        posted_raw = as_text(g("posted_date"))
        closing_raw = as_text(g("closing_date"))
        source_url = url_of("source_url") or company.careers_url
        jid = raw.source_id or fallback_job_id(
            company.name, source_url if url_of("source_url") else as_text(g("role_title"))
        )
        return Job(
            job_id=jid,
            company_name=company.name,
            role_title=as_text(g("role_title")),
            department=as_text(g("department")),
            team=as_text(g("team")),
            posted_date=parse_with(fmt.get("posted_date"), posted_raw),
            posted_date_raw=posted_raw,
            source_updated_date=parse_with(
                fmt.get("source_updated_date"), as_text(g("source_updated_date"))
            ),
            closing_date=parse_with(fmt.get("closing_date"), closing_raw),
            closing_date_raw=closing_raw,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(as_text(g("employment_type"))),
            experience_raw=exp_raw,
            experience_min_years=lo,
            experience_max_years=hi,
            salary_raw=sal.raw,
            salary_min=sal.min,
            salary_max=sal.max,
            salary_currency=sal.currency,
            salary_period=sal.period,
            description_html=html if html and "<" in html else None,
            description_text=text,
            apply_url=url_of("apply_url"),
            source_platform=cfg.get("source_platform", "Custom (JSON API)"),
            source_url=source_url,
        )
