"""Typed data models shared by the parser, verifier, API and CLI."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class Status(StrEnum):
    """Final verdict for one reference."""

    VERIFIED = "verified"
    MISMATCHED = "mismatched"
    NOT_FOUND = "not_found"
    DOI_BROKEN = "doi_broken"
    UNVERIFIABLE = "unverifiable"


STATUS_LABELS: dict[Status, str] = {
    Status.VERIFIED: "Verified",
    Status.MISMATCHED: "Mismatched",
    Status.NOT_FOUND: "Not found",
    Status.DOI_BROKEN: "DOI broken",
    Status.UNVERIFIABLE: "Could not check",
}


class Person(BaseModel):
    """An author name split into given and family parts."""

    given: str = ""
    family: str

    @property
    def display(self) -> str:
        return f"{self.given} {self.family}".strip()


class ParsedReference(BaseModel):
    """What a bibliography entry *claims*."""

    index: int
    raw: str
    title: str | None = None
    authors: list[Person] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    url: str | None = None
    arxiv_id: str | None = None
    style: str = "unknown"
    parse_confidence: float = 0.0
    parsed_by: str = "rules"


class Work(BaseModel):
    """A real scholarly record returned by Crossref or OpenAlex."""

    source: str
    source_id: str = ""
    title: str
    authors: list[Person] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    url: str | None = None
    work_type: str | None = None
    citations: int | None = None
    via_doi: bool = False
    # Scores filled in by the matcher (0-100 for similarities).
    title_similarity: float = 0.0
    author_overlap: float = 0.0
    year_delta: int | None = None
    venue_similarity: float | None = None
    score: float = 0.0

    @property
    def link(self) -> str | None:
        if self.doi:
            return f"https://doi.org/{self.doi}"
        return self.url


class FieldDiff(BaseModel):
    """Claimed vs actual for one bibliographic field."""

    field: str
    claimed: str | None
    actual: str | None
    status: str  # "match" | "mismatch" | "minor" | "missing"
    note: str | None = None


class DoiCheck(BaseModel):
    doi: str
    resolves: bool | None  # None when the resolver could not be reached
    points_to_title: str | None = None


class CheckResult(BaseModel):
    index: int
    reference: ParsedReference
    status: Status
    status_label: str
    confidence: float
    summary: str
    diffs: list[FieldDiff] = Field(default_factory=list)
    best_match: Work | None = None
    candidates: list[Work] = Field(default_factory=list)
    doi_check: DoiCheck | None = None
    errors: list[str] = Field(default_factory=list)


class Summary(BaseModel):
    total: int
    verified: int = 0
    mismatched: int = 0
    not_found: int = 0
    doi_broken: int = 0
    unverifiable: int = 0
    integrity_score: float | None = None


class Report(BaseModel):
    generated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    mode: str = "live"
    summary: Summary
    results: list[CheckResult]
