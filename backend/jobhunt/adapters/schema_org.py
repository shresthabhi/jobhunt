"""Extract schema.org JobPosting data from a page (JSON-LD first, then microdata)."""

from __future__ import annotations

import json
from typing import Any

from selectolax.lexbor import LexborHTMLParser as HTMLParser


def _walk(obj: Any):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def _is_posting(d: dict) -> bool:
    t = d.get("@type")
    return t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t)


def jsonld_job_posting(html: str) -> dict | None:
    tree = HTMLParser(html)
    for node in tree.css('script[type="application/ld+json"]'):
        try:
            # strict=False: some sites (Radisson) leave raw line breaks inside strings
            data = json.loads(node.text(strip=False) or "", strict=False)
        except json.JSONDecodeError:
            continue
        for d in _walk(data):
            if _is_posting(d):
                return d
    return None


def microdata_job_posting(html: str) -> dict | None:
    """Flat dict of itemprop -> value inside the JobPosting itemscope."""
    tree = HTMLParser(html)
    scope = tree.css_first('[itemtype*="schema.org/JobPosting"]')
    if scope is None:
        return None
    out: dict[str, Any] = {}
    for el in scope.css("[itemprop]"):
        prop = el.attributes.get("itemprop")
        if not prop or prop in out:
            continue
        if el.tag == "meta":
            out[prop] = el.attributes.get("content")
        elif prop in ("description", "responsibilities", "qualifications", "incentiveCompensation"):
            out[prop] = el.html
        else:
            out[prop] = el.attributes.get("content") or el.text(strip=True)
    return out or None


def job_posting(html: str) -> dict | None:
    return jsonld_job_posting(html) or microdata_job_posting(html)


def posting_location(p: dict) -> str | None:
    """Readable location string from a JSON-LD jobLocation (or microdata flat fields)."""
    locs = p.get("jobLocation")
    if not isinstance(locs, dict | list):  # microdata: address parts are flat props
        parts = [p.get(k) for k in ("addressLocality", "addressRegion", "addressCountry")]
        return ", ".join(x for x in parts if x) or None
    if isinstance(locs, dict):
        locs = [locs]
    out = []
    for loc in locs:
        if not isinstance(loc, dict):
            continue
        address = loc.get("address") or {}
        for addr in address if isinstance(address, list) else [address]:  # Hilti sends a list
            if isinstance(addr, str):
                out.append(addr)
                continue
            if not isinstance(addr, dict):
                continue
            country = addr.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            parts = [addr.get("addressLocality"), addr.get("addressRegion"), country]
            s = ", ".join(x for x in parts if x)
            if s:
                out.append(s)
    return "; ".join(dict.fromkeys(out)) or None
