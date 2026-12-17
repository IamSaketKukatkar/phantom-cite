"""OpenAlex API client (https://api.openalex.org)."""

from __future__ import annotations

import os
import re
from typing import Any

from ..models import Person, Work
from .http import Fetcher

BASE = "https://api.openalex.org"
SELECT = "id,doi,display_name,publication_year,authorships,primary_location,type,cited_by_count"


def _person(display_name: str) -> Person:
    if "," in display_name:  # occasionally "Brown, Tom B."
        family, _, given = display_name.partition(",")
        return Person(given=given.strip(), family=family.strip())
    parts = display_name.strip().split()
    if len(parts) == 1:
        return Person(family=parts[0])
    return Person(given=" ".join(parts[:-1]), family=parts[-1])


def _trim(item: dict[str, Any]) -> dict[str, Any]:
    location = item.get("primary_location") or {}
    source = location.get("source") or {}
    return {
        "id": item.get("id"),
        "doi": item.get("doi"),
        "title": item.get("display_name") or item.get("title") or "",
        "authors": [
            (a.get("author") or {}).get("display_name") or a.get("raw_author_name") or ""
            for a in item.get("authorships") or []
        ],
        "year": item.get("publication_year"),
        "venue": source.get("display_name"),
        "landing": location.get("landing_page_url"),
        "type": item.get("type"),
        "citations": item.get("cited_by_count"),
    }


def trim_search(payload: Any) -> Any:
    return [_trim(i) for i in (payload or {}).get("results") or []]


def trim_work(payload: Any) -> Any:
    return _trim(payload) if isinstance(payload, dict) and payload.get("id") else None


def to_work(data: dict[str, Any]) -> Work | None:
    title = re.sub(r"<[^>]+>", "", data.get("title") or "").strip()
    if not title:
        return None
    doi = data.get("doi")
    if doi:
        doi = re.sub(r"^https?://doi\.org/", "", doi).lower()
    return Work(
        source="openalex",
        source_id=data.get("id") or "",
        title=title,
        authors=[_person(n) for n in data.get("authors", []) if n.strip()],
        year=data.get("year"),
        venue=data.get("venue"),
        doi=doi or None,
        url=data.get("landing") or data.get("id"),
        work_type=data.get("type"),
        citations=data.get("citations"),
    )


def _search_text(title: str) -> str:
    # OpenAlex search treats some punctuation as syntax; plain words work best.
    return re.sub(r"[^\w\s'-]", " ", title).strip()


class OpenAlexClient:
    name = "openalex"

    def __init__(self, fetcher: Fetcher) -> None:
        self.fetcher = fetcher

    def _auth(self) -> dict[str, str]:
        # Optional: OpenAlex's free per-key budget. Never part of cache/fixture keys.
        key = os.environ.get("OPENALEX_API_KEY")
        return {"api_key": key} if key else {}

    async def search(self, title: str, rows: int = 5, year: int | None = None) -> list[Work]:
        params: dict[str, Any] = {"search": _search_text(title), "per_page": rows, "select": SELECT}
        if year:
            # Narrowing to the claimed year +/- 1 surfaces the canonical record when many
            # later papers reuse the same words in their titles.
            params["filter"] = f"publication_year:{year - 1}-{year + 1}"
        result = await self.fetcher.get_json(
            f"{BASE}/works", params, transform=trim_search, secret_params=self._auth()
        )
        works = [to_work(item) for item in result.data or []]
        return [w for w in works if w]

    async def by_doi(self, doi: str) -> Work | None:
        result = await self.fetcher.get_json(
            f"{BASE}/works/doi:{doi.lower()}",
            {"select": SELECT},
            transform=trim_work,
            secret_params=self._auth(),
        )
        if result.status != 200 or not result.data:
            return None
        return to_work(result.data)
