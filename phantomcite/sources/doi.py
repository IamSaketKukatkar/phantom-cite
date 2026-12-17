"""DOI existence checks via the doi.org Handle API."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from .http import Fetcher

HANDLE_API = "https://doi.org/api/handles"


def _trim(payload: Any) -> Any:
    return {"responseCode": (payload or {}).get("responseCode")}


class DoiResolver:
    """``resolves(doi)`` is True when doi.org knows the handle, False when it does not."""

    def __init__(self, fetcher: Fetcher) -> None:
        self.fetcher = fetcher

    async def resolves(self, doi: str) -> bool:
        result = await self.fetcher.get_json(
            f"{HANDLE_API}/{quote(doi, safe='/')}", transform=_trim
        )
        if result.status == 404:
            return False
        return bool(result.data) and result.data.get("responseCode") == 1
