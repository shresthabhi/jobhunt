"""Config-driven adapter for careers pages that list jobs as HTML cards.

custom_configs/{slug}.yaml with `type: cards` (see README_configs.md). Every field names where it
comes from: a CSS selector inside the card (text, inner HTML or an attribute), optionally narrowed
by a regex. Optional per-job page reads take a description selector and *labelled* values
("Experience range" -> the element next to that label). Nothing is read by position or guessed:
a field the config doesn't name stays null, and a relative date ("3 months ago") is kept raw only.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote, urljoin

import httpx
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
from jobhunt.adapters.custom_json import CustomJsonAdapter, as_text, get_path, load_config
from jobhunt.adapters.generic_browser import GenericBrowserAdapter, link_base, listing_total
from jobhunt.adapters.schema_org import job_posting
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed
from jobhunt.util import utcnow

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
    if label := spec.get("label"):
        return _labelled(card, spec["css"], label)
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


def _labelled(tree: HTMLParser | LexborNode, label_css: str, label: str) -> str | None:
    """The value element right after the element whose whole text is `label`."""
    for n in tree.css(label_css):
        if _norm(n.text()) == label:
            sib = n.next
            while sib is not None and (sib.tag in ("-text", "#text") and not sib.text(strip=True)):
                sib = sib.next
            return _norm(sib.text(separator=" ")) if sib is not None else None
    return None


def _days_ago(text: str) -> date | None:
    """ "54 minutes ago", "3 days ago"; weeks, months and years are too vague to be a date."""
    m = re.search(r"(\d+)\s*(minute|min|hour|hr|day)s?\s+ago", text, re.I)
    if not m:
        return None
    unit = m[2].lower()
    span = timedelta(**{{"min": "minutes", "hr": "hours"}.get(unit, unit + "s"): int(m[1])})
    return (utcnow() - span).date()


def _row_id(company: CompanyRef, row: dict, cfg: dict) -> str:
    """The id of a card without one of its own: from its link, else from its title and place, or
    from the config's `id_fields` where several jobs share those."""
    if (link := row.get("source_url")) and link != cfg.get("list_url"):
        return fallback_job_id(company.name, link)
    texts = [row.get(f) for f in cfg.get("id_fields") or ("role_title", "location")]
    return fallback_job_id(
        company.name, "|".join(t for t in (_norm(unescape_html(v)) for v in texts if v) if t)
    )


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
        if cfg is None:
            raise AdapterError(f"no custom_configs/{company.slug}.yaml")
        self.partial = bool(cfg.get("partial"))
        url = cfg["list_url"]
        fields = cfg.get("fields") or {}
        rows: dict[str, dict] = {}
        # id() of a row -> address of its job page, when that changes on every load (detail.link):
        # used to open the page, never stored and never part of the job's identity
        links: dict[int, str] = {}
        link_spec = (cfg.get("detail") or {}).get("link")
        n_cards = 0
        total = None
        paging = cfg.get("paging") or {}

        def add_cards(text: str, page_url: str) -> int:
            """Parse one list page into `rows`; return how many new jobs it added."""
            nonlocal n_cards, total
            tree = HTMLParser(text)
            base = link_base(tree, page_url)
            if paging.get("total") and not rows:
                total = listing_total(tree, paging["total"])
            cards = tree.css(cfg["card"])
            n_cards += len(cards)
            before = len(rows)
            for card in cards:
                row = {k: _pick(card, spec, base) for k, spec in fields.items()}
                skip = cfg.get("skip_title_regex")  # e.g. "Open Applications" placeholders
                if skip and row.get("role_title") and re.search(skip, row["role_title"], re.I):
                    continue
                if not row.get("role_title"):
                    continue
                # the same job can appear twice (e.g. two buttons); without an id or link, only a
                # card whose every field matches is the same job (same title in two cities = two)
                key = row.get("job_id") or row.get("source_url") or repr(sorted(row.items()))
                if rows.setdefault(key, row) is row and link_spec:
                    links[id(row)] = _pick(card, link_spec, base)
            return len(rows) - before

        async def list_page(page_url: str) -> tuple[str, str]:
            if cfg.get("render_list"):
                final_url, html = await GenericBrowserAdapter()._render(client, page_url)
                return html, final_url
            response = await client.get_html(page_url)
            if response.status_code != 200:
                raise AdapterError(f"HTTP {response.status_code} from {page_url}")
            return response.text, page_url

        stopped = None
        if paging.get("next_click"):
            pages, stopped = await GenericBrowserAdapter()._click_through(
                client,
                url,
                paging,
                lambda page_url, html: add_cards(html, page_url),
                skip=lambda job_id: job_id in company.known_ids,
            )
            self.partial |= stopped is not None
        else:
            try:
                html, page_url = await list_page(url)
                add_cards(html, page_url)
                pages = 1
            except (AdapterError, RobotsDisallowed, httpx.TransportError) as exc:
                if not cfg.get("supplemental_embedded"):
                    raise
                self.partial = True
                stopped = str(exc)
                pages = 0
        if not paging.get("next_click") and paging.get("url") and rows:
            # next list pages until one adds no new jobs (no cap; PAGE_GUARD stops a site that
            # keeps serving pages forever)
            size = int(paging.get("size", 0) or 0)
            next_selector = paging.get("next_selector")
            for n in range(int(paging.get("start", 2)), PAGE_GUARD + 1):
                if next_selector and not HTMLParser(html).css_first(next_selector):
                    break
                next_url = paging["url"].format(page=n, offset=(n - 1) * size)
                try:
                    html, page_url = await list_page(next_url)
                except AdapterError:
                    self.partial = True
                    break
                pages += 1
                if add_cards(html, page_url) == 0:
                    if next_selector:
                        self.partial = True
                    break
            else:
                self.partial = True
        if paging.get("total") and total != len(rows):
            self.partial = True
            stopped = stopped or "listing count did not reconcile"
        known: set[int] = set()  # id() of rows whose description is already stored

        def is_known(row: dict) -> bool:
            # the id normalize() will give this row
            if (row.get("job_id") or _row_id(company, row, cfg)) in company.known_ids:
                known.add(id(row))
                return True
            return False

        if (paging.get("open_card") or {}).get("page_id"):
            for row in rows.values():  # jobs whose page wasn't opened, as their text is stored
                is_known(row)
        if det := cfg.get("detail"):
            for i, row in enumerate(rows.values(), 1):
                page_url = links.get(id(row)) or row.get("source_url")
                if not page_url or is_known(row):
                    continue
                if (only := det.get("when")) and not re.search(
                    only["regex"], row.get(only["field"]) or ""
                ):
                    continue  # the list already has all there is
                progress.stage(f"fetching job pages {i}/{len(rows)}")
                pr = await client.get_html(page_url, detail=True)
                if pr.status_code != 200:
                    continue
                page = HTMLParser(pr.text)
                for node in page.css(det["remove"]) if det.get("remove") else []:
                    node.decompose()
                for node in page.css(det["remove_repeats"]) if det.get("remove_repeats") else []:
                    words = _norm(node.text())
                    if not words or (_norm(page.body.text()) or "").count(words) > 1:
                        node.decompose()
                if css := det.get("description"):  # every match, in page order
                    nodes = page.css(css) if det.get("description_all") else [page.css_first(css)]
                    parts = [n.inner_html for n in nodes if n is not None]
                    row["_description_html"] = "\n".join(parts) or None
                for field, spec in (det.get("fields") or {}).items():  # read from the job page
                    row[field] = (
                        row.get(field)
                        or _pick(page.body, spec, page_url)
                        or _pick(page.root, spec, page_url)  # data in the page's <head>
                    )
                for field, label in (det.get("labels") or {}).items():
                    row.setdefault(field, None)
                    row[field] = row[field] or _labelled(page, det.get("label_css", "*"), label)
        self.last_note = (
            f"{len(rows)} jobs from {n_cards} cards matching {cfg['card']!r} on {url}"
            + (f" (+{pages - 1} more list pages)" if pages > 1 else "")
            + (f"; {total} advertised" if total is not None else "")
            + (f"; pagination stopped: {stopped}" if stopped else "")
        )
        for source in cfg.get("supplemental_embedded", []):
            name = source["name"]
            added = []
            try:
                payload = await CustomJsonAdapter()._embedded(client, source, {})
                items = get_path(payload, source["items_path"])
                count = as_text(get_path(payload, source["total_path"]))
                if not isinstance(items, list) or not count or not count.isdecimal():
                    raise AdapterError("unexpected listing data")
                for item in items:
                    row = {k: as_text(get_path(item, v)) for k, v in source["fields"].items()}
                    if (template := source.get("url_template")) and row.get("job_id"):
                        row["source_url"] = template.format(id=quote(row["job_id"], safe=""))
                    if not (row.get("job_id") and row.get("role_title") and row.get("source_url")):
                        continue
                    jid = f"{source['id_prefix']}{row['job_id']}"
                    row["job_id"] = jid
                    row["source_url"] = urljoin(source["url"], row["source_url"])
                    row["_posted_date_format"] = source.get("posted_date_format")
                    if jid not in rows:
                        rows[jid] = row
                        added.append(row)
                self.partial |= len(added) != int(count)
                self.last_note += f"; {name}: {len(added)}/{count} advertised"
            except (AdapterError, RobotsDisallowed, httpx.TransportError, ValueError) as exc:
                self.partial = True
                self.last_note += f"; {name} unavailable: {exc}"
            if source.get("structured_detail"):
                for row in added:
                    if is_known(row):
                        continue
                    try:
                        detail_page = await client.get_html(
                            row["source_url"], detail=True, retry_on_throttle=False
                        )
                    except (RobotsDisallowed, httpx.TransportError):
                        continue
                    if detail_page.status_code in (429, 503):
                        break
                    if detail_page.status_code == 200:
                        posting = job_posting(detail_page.text) or {}
                        row["_description_html"] = posting.get("description")
        if not rows and cfg.get("min_jobs", 0) > 0:
            raise AdapterError(f"no jobs collected on {url}: {self.last_note}")
        # listing_only for known rows: storage keeps the fields their job page filled in before
        return [RawJob(source_id=row.get("job_id"), source_url=row.get("source_url") or url,
                       listing=row, listing_only=id(row) in known)
                for row in rows.values()]  # fmt: skip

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
        fmt = row.get("_posted_date_format") or (cfg.get("date_formats") or {}).get("posted_date")
        # only exact dates are parsed; "3 months ago" style values are kept raw
        posted = None
        if posted_raw and fmt == "human":
            posted = parse_human_date(posted_raw)
        elif posted_raw and fmt == "iso":
            posted = parse_date(posted_raw)
        elif posted_raw and fmt == "ago":
            posted = _days_ago(posted_raw)
        elif fmt == "dmy" and (  # "25-12-2026", for a site known to write the day first
            m := re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", posted_raw or "")
        ):
            posted = parse_date(f"{m[3]}-{m[2]:0>2}-{m[1]:0>2}")
        html = row.get("_description_html") or row.get("description_html")
        title = row.get("role_title")
        return Job(
            job_id=raw.source_id or _row_id(company, raw.listing, cfg),
            company_name=company.name,
            role_title=title,
            department=row.get("department"),
            posted_date=posted,
            posted_date_raw=posted_raw,
            closing_date=parse_human_date(row.get("closing_date")),
            closing_date_raw=row.get("closing_date"),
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
