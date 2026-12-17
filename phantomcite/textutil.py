"""Small text-normalisation helpers used across the package."""

from __future__ import annotations

import re
import unicodedata

_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_WS = re.compile(r"\s+")

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
URL_RE = re.compile(r"https?://[^\s<>\"]+", re.IGNORECASE)
ARXIV_RE = re.compile(
    r"(?:arxiv(?:\.org/(?:abs|pdf)/|:\s*|\s+preprint\s+arxiv:\s*))(\d{4}\.\d{4,5})(?:v\d+)?",
    re.IGNORECASE,
)


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def normalize_title(text: str | None) -> str:
    """Lower-case, accent-free, punctuation-free, single-spaced."""
    if not text:
        return ""
    text = strip_accents(text).lower().replace("&", " and ")
    text = re.sub(r"<[^>]+>", " ", text)  # Crossref titles sometimes contain markup
    text = _PUNCT.sub(" ", text)
    return _WS.sub(" ", text).strip()


def surname_key(name: str) -> str:
    """Comparable key for a family name: 'O’Neil-Smith' -> 'oneilsmith'."""
    return re.sub(r"[^a-z]", "", strip_accents(name).lower())


def clean_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    doi = doi.strip()
    doi = re.sub(r"^(?:https?://)?(?:dx\.)?doi\.org/", "", doi, flags=re.IGNORECASE)
    doi = re.sub(r"^doi:\s*", "", doi, flags=re.IGNORECASE)
    doi = doi.rstrip(".,;)]}>")
    return doi or None


def find_doi(text: str) -> str | None:
    match = DOI_RE.search(text)
    return clean_doi(match.group(1)) if match else None


def collapse_ws(text: str) -> str:
    return _WS.sub(" ", text).strip()
