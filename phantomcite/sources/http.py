"""HTTP access layer: caching, polite rate limiting, retries and offline modes.

Every external request in Phantom Cite goes through :class:`Fetcher`, which makes
three behaviours swappable without touching the verification logic:

* ``live``    – SQLite cache first, then the network (responses are cached).
* ``offline`` – cache only; nothing leaves the machine.
* ``demo``    – answers come from a recorded fixture file shipped with the package.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from ..cache import Cache

USER_AGENT = "phantom-cite/1.0"
DEMO_FIXTURE = Path(__file__).resolve().parent.parent / "data" / "demo_fixture.json"

# Minimum seconds between requests to the same host (Crossref asks for <= ~5 rps
# from anonymous clients; OpenAlex allows 10 rps).
HOST_INTERVALS: dict[str, float] = {
    "api.crossref.org": 0.25,
    "api.openalex.org": 0.12,
    "doi.org": 0.12,
}
DEFAULT_INTERVAL = 0.1


class SourceUnavailable(RuntimeError):
    """The upstream source could not be reached (network down, offline mode, 5xx...)."""


@dataclass
class FetchResult:
    status: int
    data: Any


def cache_key(url: str, params: dict[str, Any] | None = None) -> str:
    if not params:
        return url
    return f"{url}?{urlencode(sorted((k, str(v)) for k, v in params.items()))}"


class _HostThrottle:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}

    async def wait(self, host: str) -> None:
        interval = HOST_INTERVALS.get(host, DEFAULT_INTERVAL)
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            elapsed = time.monotonic() - self._last.get(host, 0.0)
            if elapsed < interval:
                await asyncio.sleep(interval - elapsed)
            self._last[host] = time.monotonic()


class Fetcher:
    """Fetch JSON with cache, throttling and graceful degradation."""

    def __init__(
        self,
        mode: str = "live",
        cache: Cache | None = None,
        client: httpx.AsyncClient | None = None,
        fixture_path: Path | None = None,
        timeout: float = 12.0,
        retries: int = 2,
    ) -> None:
        if mode not in {"live", "offline", "demo"}:
            raise ValueError(f"unknown mode {mode!r}")
        self.mode = mode
        self.cache = cache
        self.retries = retries
        self._client = client
        self._owns_client = client is None
        self._timeout = timeout
        self._throttle = _HostThrottle()
        self.recorded: dict[str, dict[str, Any]] = {}
        self.fixture: dict[str, dict[str, Any]] = {}
        if mode == "demo":
            path = fixture_path or DEMO_FIXTURE
            if path.exists():
                self.fixture = json.loads(path.read_text(encoding="utf-8"))

    async def __aenter__(self) -> Fetcher:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                follow_redirects=True,
            )
        return self._client

    async def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        transform: Callable[[Any], Any] | None = None,
        secret_params: dict[str, Any] | None = None,
    ) -> FetchResult:
        """GET ``url`` and return the (transformed) JSON body.

        404 responses are a normal answer (``FetchResult(404, None)``) and are cached,
        because "this DOI does not exist" is exactly the signal we are looking for.
        """
        key = cache_key(url, params)

        if self.mode == "demo":
            hit = self.fixture.get(key)
            if hit is None:
                raise SourceUnavailable("not in the offline demo fixture")
            return FetchResult(hit["status"], hit["data"])

        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                self.recorded[key] = cached
                return FetchResult(cached["status"], cached["data"])

        if self.mode == "offline":
            raise SourceUnavailable("offline mode and no cached response")

        host = urlsplit(url).hostname or ""
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            await self._throttle.wait(host)
            try:
                response = await self._http().get(
                    url, params={**(params or {}), **(secret_params or {})}
                )
            except httpx.HTTPError as exc:
                last_error = exc
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            if response.status_code == 404:
                entry = {"status": 404, "data": None}
                self._store(key, entry)
                return FetchResult(404, None)
            if response.status_code == 429 or response.status_code >= 500:
                last_error = SourceUnavailable(f"{host} returned {response.status_code}")
                retry_after = response.headers.get("retry-after", "")
                delay = float(retry_after) if retry_after.isdigit() else 1.0 * (attempt + 1)
                await asyncio.sleep(min(delay, 5.0))
                continue
            if response.status_code >= 400:
                raise SourceUnavailable(f"{host} returned {response.status_code}")
            entry = {"status": response.status_code, "data": _safe_json(response, transform)}
            self._store(key, entry)
            return FetchResult(entry["status"], entry["data"])
        raise SourceUnavailable(f"{host} unreachable: {last_error}")

    def _store(self, key: str, entry: dict[str, Any]) -> None:
        self.recorded[key] = entry
        if self.cache is not None:
            self.cache.set(key, entry)


def _safe_json(response: httpx.Response, transform: Callable[[Any], Any] | None) -> Any:
    try:
        payload = response.json()
    except ValueError:
        return None
    return transform(payload) if transform else payload
