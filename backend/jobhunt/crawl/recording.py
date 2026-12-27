"""Record real HTTP responses to a fixture directory, and replay them in tests (no network)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from jobhunt.crawl.polite import CachedResponse, PoliteClient


def _key(method: str, url: str, json_body, accept: str, form=None) -> str:
    body = json.dumps(json_body, sort_keys=True) if json_body is not None else ""
    if form is not None:  # only form requests get the extra part, so older keys are unchanged
        body += " form=" + json.dumps(form, sort_keys=True)
    return hashlib.sha1(f"{method} {url} {body} {accept}".encode()).hexdigest()[:16]


class RecordingClient:
    """Wraps a PoliteClient; every response is also written to `fixture_dir`."""

    def __init__(self, inner: PoliteClient, fixture_dir: Path, max_text: int = 400_000):
        self.inner = inner
        self.dir = fixture_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.max_text = max_text
        self.index_path = self.dir / "index.json"
        self.index = json.loads(self.index_path.read_text()) if self.index_path.exists() else {}
        self.limiter = inner.limiter
        self.robots = inner.robots

    async def request(
        self,
        method,
        url,
        *,
        json_body=None,
        form=None,
        headers=None,
        use_cache=True,
        detail=False,
        retry_on_throttle=True,
        store=True,
    ):
        r = await self.inner.request(
            method,
            url,
            json_body=json_body,
            form=form,
            headers=headers,
            use_cache=use_cache,
            detail=detail,
            retry_on_throttle=retry_on_throttle,
            store=store,
        )
        k = _key(method, url, json_body, (headers or {}).get("Accept", ""), form)
        (self.dir / f"{k}.json").write_text(json.dumps(r.__dict__ | {"from_cache": False}))
        self.index[k] = f"{method} {url}"
        self.index_path.write_text(json.dumps(self.index, indent=1, sort_keys=True))
        return r

    async def get(self, url, **kw):
        return await self.request("GET", url, **kw)

    async def get_html(self, url, **kw):
        headers = {
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            **kw.pop("headers", {}),
        }
        return await self.request("GET", url, headers=headers, **kw)

    async def post(self, url, **kw):
        return await self.request("POST", url, **kw)

    def discard_cached_post(self, url: str, body: dict) -> None:
        self.inner.discard_cached_post(url, body)

    def save_rendered(self, url: str, final_url: str, html: str) -> None:
        """Browser-rendered pages (Playwright) are recorded too, so tests can replay them."""
        k = _key("RENDER", url, None, "")
        (self.dir / f"{k}.json").write_text(json.dumps({"final_url": final_url, "html": html}))
        self.index[k] = f"RENDER {url}"
        self.index_path.write_text(json.dumps(self.index, indent=1, sort_keys=True))


class ReplayClient:
    """Serves responses recorded by RecordingClient. Unknown requests -> 404 (and are listed)."""

    def __init__(self, fixture_dir: Path):
        self.dir = fixture_dir
        self.missed: list[str] = []

    async def request(
        self,
        method,
        url,
        *,
        json_body=None,
        form=None,
        headers=None,
        use_cache=True,
        detail=False,
        retry_on_throttle=True,
        store=True,
    ):
        k = _key(method, url, json_body, (headers or {}).get("Accept", ""), form)
        p = self.dir / f"{k}.json"
        if not p.exists():
            self.missed.append(f"{method} {url}")
            return CachedResponse(url, 404, {}, "")
        d = json.loads(p.read_text())
        return CachedResponse(d["url"], d["status_code"], d["headers"], d["text"], True)

    async def get(self, url, **kw):
        return await self.request("GET", url, **kw)

    async def get_html(self, url, **kw):
        headers = {
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            **kw.pop("headers", {}),
        }
        return await self.request("GET", url, headers=headers, **kw)

    async def post(self, url, **kw):
        return await self.request("POST", url, **kw)

    def discard_cached_post(self, url: str, body: dict) -> None:
        """Recorded fixtures are immutable."""

    def rendered(self, url: str) -> tuple[str, str] | None:
        p = self.dir / f"{_key('RENDER', url, None, '')}.json"
        if not p.exists():
            self.missed.append(f"RENDER {url}")
            return None
        d = json.loads(p.read_text())
        return d["final_url"], d["html"]
