"""All adapters. Any module in jobhunt/adapters/ defining a class with `name`, `can_handle`,
`fetch_jobs` and `normalize` is registered automatically (no central list to edit)."""

from __future__ import annotations

import importlib
import inspect
import pkgutil

import jobhunt.adapters as pkg
from jobhunt.adapters.base import CompanyRef, JobAdapter

_SKIP = {"base", "registry", "runner", "schema_org", "record_fixture", "gen_browser_configs"}


def _discover() -> list[JobAdapter]:
    found: list[JobAdapter] = []
    for mod in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda m: m.name):
        if mod.name in _SKIP or mod.name.startswith("_"):
            continue
        module = importlib.import_module(f"{pkg.__name__}.{mod.name}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__:
                continue
            if all(hasattr(cls, a) for a in ("name", "can_handle", "fetch_jobs", "normalize")):
                found.append(cls())
    # generic fallbacks must be tried last
    found.sort(key=lambda a: getattr(a, "priority", 0))
    return found


ADAPTERS: list[JobAdapter] = _discover()


def adapter_for(company: CompanyRef) -> JobAdapter | None:
    return next((a for a in ADAPTERS if a.can_handle(company)), None)


def adapter_by_name(name: str) -> JobAdapter | None:
    return next((a for a in ADAPTERS if a.name == name), None)
