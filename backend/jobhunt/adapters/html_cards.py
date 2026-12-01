"""Config-driven adapter for careers pages that list jobs as HTML cards.

custom_configs/{slug}.yaml with `type: cards` (see README_configs.md). Every field names where it
comes from: a CSS selector inside the card (text, inner HTML or an attribute), optionally narrowed
by a regex. Optional per-job page reads take a description selector and *labelled* values
("Experience range" -> the element next to that label). Nothing is read by position or guessed:
a field the config doesn't name stays null, and a relative date ("3 months ago") is kept raw only.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode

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
    unescape_html,
)  # fmt: skip
from jobhunt.adapters.custom_json import load_config
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient

_TEXT_FIELDS = ("job_id", "role_title", "department", "location", "workplace_type",
                "employment_type", "experience", "posted_date")  # fmt: skip


def _norm(s: str | None) -> str | None:
    return clean(re.sub(r"\s+", " ", s)) if s else None


def _pick(card: LexborNode, spec: Any, base: str) -> str | None:
    """spec: "css" | {css | ancestor, parent_text: true, attr | html: true | own_text: true, regex,
    map} | [spec, ...] (joined). css omitted = the card itself; parent_text reads the matched element's
    parent (the text next to an icon)."""
    if spec is None:
        return None
    if isinstance(spec, list):  # several parts joined in order (e.g. description sections)
        parts = [_pick(card, s, base) for s in spec]
        return "\n".join(p for p in parts if p) or None
    if isinstance(spec, str):
        spec = {"css": spec}
    if anc := spec.get("ancestor"):  # an enclosing element (e.g. the department tab a card sits in)
        node = card.parent
        while node is not None and not (
            node.tag not in ("-text", "#text") and node.css_matches(anc)
        ):
            node = node.parent
    else:
        node = card.css_first(spec["css"]) if spec.get("css") else card
    if node is not None and spec.get("parent_text"):  # value sits beside an icon / label element
        node = node.parent
    if node is None:
        return None
    if attr := spec.get("attr"):
        val = node.attributes.get(attr)
        if val and attr in ("href", "src"):
            val = urljoin(base, val)
    elif spec.get("html"):
        val = node.inner_html
    elif spec.get("own_text"):  # the element's own text, without child badges ("New")
        val = node.text(deep=False, separator=" ", strip=True)
    else:
        val = node.text(separator=" ", strip=True)
    if val and (rx := spec.get("regex")):
        m = re.search(rx, val)
        val = m[1] if m else None
    val = val.strip() if isinstance(val, str) and val.strip() else None
    if val is not None and (labels := spec.get("map")) is not None:
        val = labels.get(val)  # value -> the label the page itself shows for it; unknown -> null
    return val


def _labelled(tree: HTMLParser, label_css: str, label: str) -> str | None:
    """The value element right after the element whose whole text is `label`."""
    for n in tree.css(label_css):
        if _norm(n.text()) == label:
            sib = n.next
            while sib is not None and (sib.tag in ("-text", "#text") and not sib.text(strip=True)):
                sib = sib.next
            return _norm(sib.text(separator=" ")) if sib is not None else None
    return None


PAGE_GUARD = 1000


class HtmlCardsAdapter:
    name = "html_cards"
    priority = 5  # after platform adapters

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return load_config(company.slug, "cards") is not None

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        cfg = load_config(company.slug, "cards")
        self.partial = False
        if cfg is None:
            raise AdapterError(f"no custom_configs/{company.slug}.yaml")
        url = cfg["list_url"]
        fields = cfg.get("fields") or {}
        rows: dict[str, dict] = {}
        n_cards = 0

        def add_cards(text: str, page_url: str) -> int:
            """Parse one list page into `rows`; return how many new jobs it added."""
            nonlocal n_cards
            cards = HTMLParser(text).css(cfg["card"])
            n_cards += len(cards)
            before = len(rows)
            for card in cards:
                row = {k: _pick(card, spec, page_url) for k, spec in fields.items()}
                skip = cfg.get("skip_title_regex")  # e.g. "Open Applications" placeholders
                if skip and row.get("role_title") and re.search(skip, row["role_title"], re.I):
                    continue
                if not row.get("role_title"):
                    continue
                # the same job can appear twice (e.g. two buttons); without an id or link, only a
                # card whose every field matches is the same job (same title in two cities = two)
                key = row.get("job_id") or row.get("source_url") or repr(sorted(row.items()))
                rows.setdefault(key, row)
            return len(rows) - before

        r = await client.get_html(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        add_cards(r.text, url)
        pages = 1
        paging = cfg.get("paging") or {}
        if paging.get("url") and rows:
            # next list pages until one adds no new jobs (no cap; PAGE_GUARD stops a site that
            # keeps serving pages forever)
            size = int(paging.get("size", 0) or 0)
            for n in range(int(paging.get("start", 2)), PAGE_GUARD + 1):
                page_url = paging["url"].format(page=n, offset=(n - 1) * size)
                rp = await client.get_html(page_url)
                if rp.status_code != 200:
                    self.partial = True
                    break
                pages += 1
                if add_cards(rp.text, page_url) == 0:
                    break
        if not rows and cfg.get("min_jobs", 0) > 0:
            raise AdapterError(f"no cards matched {cfg['card']!r} on {url}")
        if det := cfg.get("detail"):
            for i, row in enumerate(rows.values(), 1):
                if not row.get("source_url"):
                    continue
                progress.stage(f"fetching job pages {i}/{len(rows)}")
                pr = await client.get_html(row["source_url"], detail=True)
                if pr.status_code != 200:
                    continue
                page = HTMLParser(pr.text)
                if css := det.get("description"):  # every match, in page order
                    nodes = page.css(css) if det.get("description_all") else [page.css_first(css)]
                    parts = [n.inner_html for n in nodes if n is not None]
                    row["_description_html"] = "\n".join(parts) or None
                for field, spec in (det.get("fields") or {}).items():  # read from the job page
                    row[field] = row.get(field) or _pick(page.body, spec, row["source_url"])
                for field, label in (det.get("labels") or {}).items():
                    row.setdefault(field, None)
                    row[field] = row[field] or _labelled(page, det.get("label_css", "*"), label)
        self.last_note = (
            f"{len(rows)} jobs from {n_cards} cards matching {cfg['card']!r} on {url}"
            + (f" (+{pages - 1} more list pages)" if pages > 1 else "")
        )
        return [RawJob(source_id=row.get("job_id"), source_url=row.get("source_url") or url,
                       listing=row) for row in rows.values()]  # fmt: skip

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        cfg = load_config(company.slug, "cards") or {}
        row = {
            k: (_norm(unescape_html(v)) if k in _TEXT_FIELDS and v else v)
            for k, v in raw.listing.items()
        }
        loc = parse_location(row.get("location"), normalize_workplace(row.get("workplace_type")))
        if cfg.get("default_country") and cfg.get("default_country_reason") and not loc.country:
            loc.country = cfg["default_country"]
        exp_raw, lo, hi = None, None, None
        if exp := row.get("experience"):
            exp_raw, lo, hi = parse_experience(f"{exp} experience")
            exp_raw = exp_raw or exp
        posted_raw = row.get("posted_date")
        fmt = (cfg.get("date_formats") or {}).get("posted_date")
        # only absolute dates are parsed; "3 months ago" style values are kept raw
        posted = (parse_human_date(posted_raw) if fmt == "human" else parse_date(posted_raw)
                  if fmt == "iso" else None) if posted_raw else None  # fmt: skip
        html = row.get("_description_html") or row.get("description_html")
        title = row.get("role_title")
        return Job(
            job_id=raw.source_id
            or fallback_job_id(
                company.name,
                raw.source_url
                if raw.source_url != cfg.get("list_url")
                else "|".join(p for p in (title, row.get("location")) if p),
            ),
            company_name=company.name,
            role_title=title,
            department=row.get("department"),
            posted_date=posted,
            posted_date_raw=posted_raw,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(row.get("employment_type")),
            experience_raw=exp_raw,
            experience_min_years=lo,
            experience_max_years=hi,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=row.get("apply_url") or row.get("source_url"),
            source_platform=cfg.get("source_platform", "Own site (HTML cards)"),
            source_url=raw.source_url,
        )
