"""Glue between the ORM and adapters: company -> CompanyRef (with overrides), run one company."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from jobhunt.adapters.base import CompanyRef
from jobhunt.models import Company

OVERRIDES = Path(__file__).parent / "overrides.yaml"
PAUSED = Path(__file__).parent / "paused.yaml"


@lru_cache
def overrides() -> dict:
    return yaml.safe_load(OVERRIDES.read_text()) or {} if OVERRIDES.exists() else {}


@lru_cache
def paused() -> dict[str, str]:
    """Company name -> why it is not scraped for now."""
    return yaml.safe_load(PAUSED.read_text()) or {} if PAUSED.exists() else {}


def company_ref(c: Company) -> CompanyRef:
    o = overrides().get(c.name, {})
    return CompanyRef(
        name=c.name,
        slug=c.slug,
        platform=o.get("platform", c.detected_platform),
        board_token=o.get("board_token", c.board_token),
        api_endpoint=o.get("api_endpoint", c.api_endpoint),
        careers_url=o.get("careers_url", c.careers_url),
        default_country=o.get("default_country"),
    )
