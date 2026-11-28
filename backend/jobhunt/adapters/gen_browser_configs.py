"""Dev tool: draft `type: browser` configs from discovery evidence (cached rendered pages).

    uv run python -m jobhunt.adapters.gen_browser_configs [--force]

For each NEEDS_BROWSER 'Custom (HTML)' company: take the visited page with the most job-like
links, find the URL prefix those links share, and write custom_configs/{slug}.yaml with
`auto_generated: true`. Review/adjust by hand; the coverage run verifies them.
"""

from __future__ import annotations

import collections
import csv
import json
import re
import sys
from urllib.parse import urljoin, urlsplit

import yaml
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from jobhunt.adapters.custom_json import CONFIG_DIR
from jobhunt.discovery.browser import JOB_LINK, SKIP_HREF
from jobhunt.discovery.platforms import is_forbidden_host
from jobhunt.settings import get_settings


def job_links(html: str, base: str) -> list[str]:
    out = []
    for a in HTMLParser(html).css("a[href]"):
        href = urljoin(base, a.attributes.get("href") or "").split("#")[0].rstrip("/")
        ok = href.startswith("http") and JOB_LINK.search(href) and not SKIP_HREF.search(href)
        if ok and not is_forbidden_host(href) and href != base.rstrip("/") and href not in out:
            out.append(href)
    return out


def link_regex(links: list[str]) -> tuple[str, int] | None:
    """Regex for the largest group of links sharing host + leading path segment(s)."""
    groups: collections.Counter = collections.Counter()
    for u in links:
        p = urlsplit(u)
        segs = [s for s in p.path.split("/") if s]
        for depth in (2, 1):
            if len(segs) > depth:
                groups[(p.scheme, p.netloc, "/".join(segs[:depth]))] += 1
    if not groups:
        return None
    (scheme, host, prefix), n = max(groups.items(), key=lambda kv: (kv[1], len(kv[0][2])))
    if n < 2:
        return None
    return f"^{re.escape(f'{scheme}://{host}/{prefix}/')}[^?#]+", n


def main(force: bool) -> None:
    data = get_settings().data_dir
    with open(data / "discovery" / "discovery_results.csv") as f:
        rows = list(csv.DictReader(f))
    written = skipped = 0
    for row in rows:
        if row["status"] != "NEEDS_BROWSER" or row["detected_platform"] != "Custom (HTML)":
            continue
        raw = json.loads(
            next(
                p.read_text()
                for p in (data / "discovery" / "raw").glob("*.json")
                if json.loads(p.read_text())["company_name"] == row["company_name"]
            )
        )
        slug = raw["slug"]
        out = CONFIG_DIR / f"{slug}.yaml"
        if out.exists() and not force:
            skipped += 1
            continue
        best = None
        for i, page in enumerate(raw["pages"]):
            f = data / "cache" / "pages" / slug / f"p{i}.html"
            if not f.exists() or not page.get("final_url"):
                continue
            links = job_links(f.read_text(), page["final_url"])
            if best is None or len(links) > len(best[1]):
                best = (page["final_url"], links)
        if not best or not (rx := link_regex(best[1])):
            print(f"  skip {row['company_name']}: no consistent job-link pattern")
            continue
        cfg = {
            "type": "browser",
            "auto_generated": True,
            "list_url": best[0],
            "job_link_regex": rx[0],
            "max_jobs": 200,
            "evidence": f"{rx[1]} links matched on the rendered page during discovery",
            # NOTE: review before trusting: marketplaces / app-store / other-company links have
            # been produced by this heuristic before (removed: apna, internshala, adda247, kuka...)
        }
        out.write_text(yaml.safe_dump(cfg, sort_keys=False, width=200))
        written += 1
    print(f"wrote {written} configs, skipped {skipped} existing")


if __name__ == "__main__":
    main("--force" in sys.argv)
