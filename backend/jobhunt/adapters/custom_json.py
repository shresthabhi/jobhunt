"""Config-driven adapter for companies with their own JSON jobs API.

One YAML file per company in adapters/custom_configs/{slug}.yaml (type: json). Mapping is
explicit: a field is only filled if the config names the source key, and dates are only parsed
with the format the config declares (iso / human / epoch_ms / epoch_s). See README_configs.md.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin

import yaml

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
from jobhunt.crawl.polite import PoliteClient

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


def _fill(template: Any, values: dict) -> Any:
    if isinstance(template, str):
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

    async def _embedded(self, client: PoliteClient, emb: dict) -> Any:
        """JSON embedded in a server-rendered page: the value right after `marker`.

        next_rsc: the page is a Next.js app-router page whose data sits in escaped
        self.__next_f.push([1,"..."]) string chunks; decode and join them first."""
        page = await client.get_html(emb["url"])
        if page.status_code != 200:
            raise AdapterError(f"HTTP {page.status_code} from {emb['url']}")
        text = page.text
        if emb.get("unescape") == "angular_state":  # Angular TransferState: &q; = ", &a; = & ...
            for k, v in (("&q;", '"'), ("&s;", "'"), ("&l;", "<"), ("&g;", ">"), ("&a;", "&")):
                text = text.replace(k, v)
        if emb.get("next_rsc"):
            chunks = re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', text)
            text = "".join(json.loads(c) for c in chunks)
        i = text.find(emb["marker"])
        if i < 0:
            raise AdapterError(f"marker {emb['marker']!r} not found on {emb['url']}")
        try:
            value, _ = json.JSONDecoder().raw_decode(text, i + len(emb["marker"]))
        except json.JSONDecodeError as e:
            raise AdapterError(f"embedded JSON after {emb['marker']!r} did not parse") from e
        return value

    async def _details(self, client: PoliteClient, det: dict, items: list[dict]) -> None:
        """Per-job detail request (e.g. the full description): the response's `item_path` value is
        stored on the item as `_detail`, so fields can map `_detail.<key>`. A failed detail call
        leaves `_detail` unset (those fields stay null) and is counted in the note."""
        failed = 0
        for i, it in enumerate(items, 1):
            progress.stage(f"fetching job details {i}/{len(items)}")
            vals = {p: as_text(get_path(it, p)) for p in re.findall(r"\{([\w.]+)\}", det["url"])}
            if any(v is None for v in vals.values()):
                failed += 1
                continue
            url = re.sub(r"\{([\w.]+)\}", lambda m, v=vals: quote(v[m[1]], safe=""), det["url"])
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

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        cfg = load_config(company.slug, "json")
        if cfg is None:
            raise AdapterError(f"no custom_configs/{company.slug}.yaml")
        if emb := cfg.get("embedded"):  # no API: jobs are embedded in the page itself
            data = await self._embedded(client, emb)
            batch = get_path(data, cfg["items_path"]) if cfg["items_path"] != "$" else data
            if not isinstance(batch, list):
                raise AdapterError(f"items_path {cfg['items_path']!r} is not a list")
            self.partial = False
            self.last_note = f"{len(batch)} items embedded in {emb['url']}"
            id_key = (cfg.get("fields") or {}).get("job_id")
            return [
                RawJob(source_id=as_text(get_path(it, id_key)) if id_key else None,
                       source_url=None, listing=it)
                for it in batch
            ]  # fmt: skip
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
        max_pages = PAGE_GUARD  # stops on an empty page / total; guard against endless paging
        items: list[dict] = []
        total = None
        self.partial = bool(kind)  # cleared below once paging ends on a natural stop
        for i in range(max_pages if kind else 1):
            values["page"] = start + i
            values["offset"] = start + i * size
            r = await self._request(client, cfg["request"], values)
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {cfg['request']['url']}")
            try:
                data = r.json()
            except json.JSONDecodeError as e:
                raise AdapterError(f"non-JSON response from {cfg['request']['url']}") from e
            batch = get_path(data, cfg["items_path"]) if cfg["items_path"] != "$" else data
            if isinstance(batch, dict) and cfg.get("items_are_dict_values"):
                key = cfg.get("group_items_key")  # e.g. {"Sales": {"jobs": [...]}}
                groups = [
                    (v.get(key) if key and isinstance(v, dict) else v) for v in batch.values()
                ]
                batch = [x for v in groups for x in (v if isinstance(v, list) else [v]) if x]
            if not isinstance(batch, list):
                raise AdapterError(f"items_path {cfg['items_path']!r} is not a list")
            items += batch
            if pag.get("total_path"):
                total = get_path(data, pag["total_path"])
            if not kind or not batch or (size and len(batch) < size):
                self.partial = False
                break
            if total is not None and len(items) >= int(total):
                self.partial = False
                break
        self.detail_failed = 0
        if det := cfg.get("detail"):
            await self._details(client, det, items)
        self.last_note = (
            f"{len(items)} items"
            + (f" (API total {total})" if total is not None else "")
            + (f"; {self.detail_failed} detail requests failed" if self.detail_failed else "")
        )
        id_key = (cfg.get("fields") or {}).get("job_id")
        id_rx = re.compile(cfg["job_id_regex"]) if cfg.get("job_id_regex") else None
        out = []
        for it in items:
            jid = as_text(get_path(it, id_key)) if id_key else None
            if jid and id_rx:  # e.g. pull the stable numeric id out of a URL with tracking params
                m = id_rx.search(jid)
                jid = m[1] if m else None
            out.append(RawJob(source_id=jid, source_url=None, listing=it))
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        cfg = load_config(company.slug, "json") or {}
        f = cfg.get("fields") or {}
        fmt = cfg.get("date_formats") or {}
        it = raw.listing

        def g(key: str) -> Any:
            return get_path(it, f.get(key))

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
            parts = [as_text(get_path(it, p)) for p in dpath]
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
            exp_raw, lo, hi = parse_experience(
                structured=(g("experience_min"), g("experience_max"))
            )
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
