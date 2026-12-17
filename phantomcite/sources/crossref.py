"""Crossref REST API client (https://api.crossref.org)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from ..models import Person, Work
from .http import Fetcher

BASE = "https://api.crossref.org"
SELECT = "DOI,title,author,issued,container-title,type,URL,is-referenced-by-count,event"


def _year(item: dict[str, Any]) -> int | None:
    for field in ("issued", "published-print", "published-online", "created"):
        parts = (item.get(field) or {}).get("date-parts") or []
        if parts and parts[0] and parts[0][0]:
            return int(parts[0][0])
    return None


def _trim(item: dict[str, Any]) -> dict[str, Any]:
    """Keep only the fields we use, so cache and fixture stay small."""
    venue_list = item.get("container-title") or []
    event = item.get("event") or {}
    return {
        "DOI": item.get("DOI"),
        "title": (item.get("title") or [""])[0],
        "author": [
            {"given": a.get("given", ""), "family": a.get("family") or a.get("name", "")}
            for a in item.get("author") or []
            if a.get("family") or a.get("name")
        ],
        "year": _year(item),
        "venue": venue_list[0] if venue_list else event.get("name"),
        "type": item.get("type"),
        "URL": item.get("URL"),
        "citations": item.get("is-referenced-by-count"),
    }


def trim_search(payload: Any) -> Any:
    items = ((payload or {}).get("message") or {}).get("items") or []
    return [_trim(i) for i in items]


def trim_work(payload: Any) -> Any:
    message = (payload or {}).get("message")
    return _trim(message) if isinstance(message, dict) else None


def to_work(data: dict[str, Any]) -> Work | None:
    title = re.sub(r"<[^>]+>", "", data.get("title") or "").strip()
    if not title:
        return None
    doi = (data.get("DOI") or "").lower() or None
    return Work(
        source="crossref",
        source_id=doi or "",
        title=title,
        authors=[Person(given=a["given"], family=a["family"]) for a in data.get("author", [])],
        year=data.get("year"),
        venue=data.get("venue"),
        doi=doi,
        url=data.get("URL"),
        work_type=data.get("type"),
        citations=data.get("citations"),
    )


class CrossrefClient:
    name = "crossref"

    def __init__(self, fetcher: Fetcher) -> None:
        self.fetcher = fetcher

    async def search(self, query: str, rows: int = 5) -> list[Work]:
        result = await self.fetcher.get_json(
            f"{BASE}/works",
            {"query.bibliographic": query, "rows": rows, "select": SELECT},
            transform=trim_search,
        )
        works = [to_work(item) for item in result.data or []]
        return [w for w in works if w]

    async def by_doi(self, doi: str) -> Work | None:
        result = await self.fetcher.get_json(
            f"{BASE}/works/{quote(doi, safe='/')}", transform=trim_work
        )
        if result.status != 200 or not result.data:
            return None
        return to_work(result.data)
