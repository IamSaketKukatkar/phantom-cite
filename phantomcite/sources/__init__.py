"""External metadata sources (Crossref, OpenAlex, doi.org)."""

from .crossref import CrossrefClient
from .doi import DoiResolver
from .http import Fetcher, FetchResult, SourceUnavailable
from .openalex import OpenAlexClient

__all__ = [
    "CrossrefClient",
    "DoiResolver",
    "FetchResult",
    "Fetcher",
    "OpenAlexClient",
    "SourceUnavailable",
]
