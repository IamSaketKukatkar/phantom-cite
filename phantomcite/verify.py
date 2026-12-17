"""Verification engine: look a reference up, compare fields, issue a verdict."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Iterable
from typing import TypeVar

from .formatting import format_authors_short
from .matching import (
    TITLE_MATCH,
    TITLE_RELATED,
    TITLE_SAME,
    author_differences,
    first_author_matches,
    is_preprint,
    is_same_work,
    score_candidate,
)
from .models import (
    STATUS_LABELS,
    CheckResult,
    DoiCheck,
    FieldDiff,
    ParsedReference,
    Status,
    Summary,
    Work,
)
from .sources import CrossrefClient, DoiResolver, Fetcher, OpenAlexClient, SourceUnavailable
from .textutil import normalize_title

T = TypeVar("T")
SOURCE_NAMES = {"crossref": "Crossref", "openalex": "OpenAlex"}


async def _attempt(coro: Awaitable[T], errors: list[str], label: str) -> T | None:
    try:
        return await coro
    except SourceUnavailable as exc:
        errors.append(f"{label}: {exc}")
        return None


def _dedupe(works: Iterable[Work]) -> list[Work]:
    seen: set[str] = set()
    unique: list[Work] = []
    for work in sorted(works, key=lambda w: (-w.score, w.source != "crossref")):
        keys = {f"{normalize_title(work.title)}|{work.year}"}
        if work.doi:
            keys.add(work.doi)
        if keys & seen:
            continue
        seen.update(keys)
        unique.append(work)
    return unique


def _query_string(ref: ParsedReference) -> str:
    parts = [ref.title or ""]
    if ref.authors:
        parts.append(ref.authors[0].family)
    if ref.year:
        parts.append(str(ref.year))
    return " ".join(p for p in parts if p)


class Verifier:
    """Checks references against Crossref, OpenAlex and doi.org."""

    def __init__(self, fetcher: Fetcher, concurrency: int = 4) -> None:
        self.fetcher = fetcher
        self.crossref = CrossrefClient(fetcher)
        self.openalex = OpenAlexClient(fetcher)
        self.doi = DoiResolver(fetcher)
        self.concurrency = concurrency

    # ------------------------------------------------------------------ lookup
    async def _gather_candidates(
        self, ref: ParsedReference, errors: list[str]
    ) -> tuple[list[Work], DoiCheck | None, int]:
        """Return (candidates, doi check, number of lookups that succeeded)."""
        candidates: list[Work] = []
        succeeded = 0
        doi_check: DoiCheck | None = None

        if ref.doi:
            resolves = await _attempt(self.doi.resolves(ref.doi), errors, "doi.org")
            doi_check = DoiCheck(doi=ref.doi, resolves=resolves)
            if resolves is not None:
                succeeded += 1
            if resolves:
                record = await _attempt(self.crossref.by_doi(ref.doi), errors, "Crossref")
                if record is None:
                    record = await _attempt(self.openalex.by_doi(ref.doi), errors, "OpenAlex")
                if record is not None:
                    record.via_doi = True
                    doi_check.points_to_title = record.title
                    candidates.append(record)
        elif ref.arxiv_id:
            record = await _attempt(
                self.openalex.by_doi(f"10.48550/arxiv.{ref.arxiv_id}"), errors, "OpenAlex"
            )
            if record is not None:
                succeeded += 1
                candidates.append(record)

        if ref.title:
            lookups = [
                _attempt(self.crossref.search(_query_string(ref)), errors, "Crossref"),
                _attempt(self.openalex.search(ref.title), errors, "OpenAlex"),
            ]
            if ref.year:
                lookups.append(
                    _attempt(self.openalex.search(ref.title, year=ref.year), [], "OpenAlex")
                )
            results = await asyncio.gather(*lookups)
            for i, hits in enumerate(results):
                if hits is not None:
                    succeeded += 1 if i < 2 else 0
                    candidates.extend(hits)
        return candidates, doi_check, succeeded

    # ----------------------------------------------------------------- verdict
    async def check(self, ref: ParsedReference) -> CheckResult:
        errors: list[str] = []
        if not ref.title and not ref.doi and not ref.arxiv_id:
            return _result(
                ref,
                Status.UNVERIFIABLE,
                0.0,
                "Could not identify a title or DOI in this entry.",
                errors=errors,
            )

        candidates, doi_check, succeeded = await self._gather_candidates(ref, errors)
        if succeeded == 0:
            return _result(
                ref,
                Status.UNVERIFIABLE,
                0.0,
                "No metadata source could be reached, so this entry was not checked.",
                doi_check=doi_check,
                errors=errors,
            )

        for work in candidates:
            score_candidate(ref, work)
        ranked = _dedupe(candidates)
        if not ref.title:
            return _bare_identifier_result(ref, ranked, doi_check, errors)

        best = ranked[0] if ranked else None
        same = [w for w in ranked if is_same_work(ref, w)]
        if not same:
            # Identical title and year but a disjoint author list: the work exists and the
            # authors were invented. Anything weaker is a different work sharing a title.
            same = [
                w
                for w in ranked
                if w.title_similarity >= TITLE_SAME
                and w.year_delta is not None
                and w.year_delta <= 1
            ]
        if same:
            best = same[0]
        best_title = best.title_similarity if best else 0.0

        doi_broken = doi_check is not None and doi_check.resolves is False
        doi_record = next((w for w in candidates if w.via_doi), None)
        doi_points_elsewhere = bool(doi_record and doi_record.title_similarity < TITLE_RELATED)

        authors_known = bool(ref.authors) and best is not None and bool(best.authors)
        exists = bool(same) or (
            best is not None and best_title >= TITLE_MATCH and not authors_known
        )
        namesake = None if exists or best is None or best_title < TITLE_MATCH else best
        garbled = (
            best is not None
            and TITLE_RELATED <= best_title < TITLE_MATCH
            and (
                best.author_overlap >= 0.5 or bool(first_author_matches(ref.authors, best.authors))
            )
            and (best.year_delta is None or best.year_delta <= 1)
        )

        diffs = (
            _field_diffs(ref, best, same, doi_check, doi_record)
            if best and (exists or garbled)
            else _claim_only_diffs(ref, doi_check, doi_record)
        )

        partial = succeeded < (3 if ref.doi else 2)
        if doi_broken:
            if exists or garbled:
                summary = f"The DOI {ref.doi} does not resolve, but the paper exists" + (
                    f" with DOI {best.doi}." if best and best.doi else "."
                )
            else:
                summary = (
                    f"The DOI {ref.doi} does not resolve and no matching paper was found. "
                    "This reference is very likely fabricated."
                )
            return _result(
                ref,
                Status.DOI_BROKEN,
                0.97,
                summary,
                diffs,
                best if exists or garbled else None,
                ranked,
                doi_check,
                errors,
            )

        if not (exists or garbled):
            confidence = min(0.97, max(0.5, 0.5 + (TITLE_MATCH - best_title) / 100))
            if partial:
                confidence *= 0.85
            summary = "No published work matches this title"
            summary += " and author list." if ref.authors else "."
            if namesake is not None:
                summary += (
                    f' A different work shares the title: "{namesake.title}" by '
                    f"{format_authors_short(namesake.authors, 2) or 'unknown authors'}"
                    f"{f' ({namesake.year})' if namesake.year else ''}."
                )
            elif doi_points_elsewhere and doi_record:
                summary += f' Its DOI belongs to a different paper: "{doi_record.title}".'
            elif ranked:
                summary += f" Closest record: {best_title:.0f}% title similarity."
            return _result(
                ref, Status.NOT_FOUND, confidence, summary, diffs, None, ranked, doi_check, errors
            )

        assert best is not None
        problems = [d for d in diffs if d.status == "mismatch"]
        confidence = round(min(0.99, max(0.5, best.score / 100)), 2)
        if problems:
            fields = ", ".join(d.field for d in problems)
            summary = f"The paper exists, but the citation gets the {fields} wrong."
            return _result(
                ref, Status.MISMATCHED, confidence, summary, diffs, best, ranked, doi_check, errors
            )
        summary = "Matches a published record"
        summary += f" ({SOURCE_NAMES.get(best.source, best.source)}" + (
            f", doi:{best.doi})." if best.doi else ")."
        )
        return _result(
            ref, Status.VERIFIED, confidence, summary, diffs, best, ranked, doi_check, errors
        )

    async def check_all(self, refs: list[ParsedReference]) -> AsyncIterator[CheckResult]:
        """Yield results as soon as each reference finishes (not in input order)."""
        semaphore = asyncio.Semaphore(self.concurrency)

        async def run(ref: ParsedReference) -> CheckResult:
            async with semaphore:
                try:
                    return await self.check(ref)
                except Exception as exc:  # never let one bad entry kill the batch
                    return _result(
                        ref,
                        Status.UNVERIFIABLE,
                        0.0,
                        "Unexpected error while checking this entry.",
                        errors=[f"{type(exc).__name__}: {exc}"],
                    )

        tasks = [asyncio.create_task(run(ref)) for ref in refs]
        try:
            for finished in asyncio.as_completed(tasks):
                yield await finished
        finally:
            for task in tasks:
                task.cancel()


# ---------------------------------------------------------------------- helpers
def _result(
    ref: ParsedReference,
    status: Status,
    confidence: float,
    summary: str,
    diffs: list[FieldDiff] | None = None,
    best: Work | None = None,
    candidates: list[Work] | None = None,
    doi_check: DoiCheck | None = None,
    errors: list[str] | None = None,
) -> CheckResult:
    return CheckResult(
        index=ref.index,
        reference=ref,
        status=status,
        status_label=STATUS_LABELS[status],
        confidence=round(confidence, 2),
        summary=summary,
        diffs=diffs or [],
        best_match=best,
        candidates=[w for w in (candidates or []) if w is best or w.title_similarity >= 40][:3],
        doi_check=doi_check,
        errors=errors or [],
    )


def _bare_identifier_result(
    ref: ParsedReference, ranked: list[Work], doi_check: DoiCheck | None, errors: list[str]
) -> CheckResult:
    record = next((w for w in ranked if w.via_doi), None) or (ranked[0] if ranked else None)
    if doi_check is not None and doi_check.resolves is False:
        return _result(
            ref,
            Status.DOI_BROKEN,
            0.97,
            f"The DOI {ref.doi} is not registered with doi.org.",
            doi_check=doi_check,
            errors=errors,
        )
    if record is None:
        if doi_check and doi_check.resolves:
            return _result(
                ref,
                Status.VERIFIED,
                0.7,
                "The DOI resolves, but no bibliographic metadata was found for it.",
                doi_check=doi_check,
                errors=errors,
            )
        return _result(
            ref,
            Status.NOT_FOUND,
            0.6,
            "The identifier did not match any record.",
            doi_check=doi_check,
            errors=errors,
        )
    diffs = [
        FieldDiff(field="title", claimed=None, actual=record.title, status="missing"),
        FieldDiff(
            field="authors",
            claimed=None,
            actual=format_authors_short(record.authors),
            status="missing",
        ),
        FieldDiff(field="year", claimed=None, actual=_s(record.year), status="missing"),
    ]
    return _result(
        ref,
        Status.VERIFIED,
        0.95,
        f'The identifier resolves to "{record.title}".',
        diffs,
        record,
        ranked,
        doi_check,
        errors,
    )


def _is_preprint_record(work: Work) -> bool:
    return (
        is_preprint(work.venue)
        or work.work_type in ("posted-content", "preprint")
        or bool(work.doi and work.doi.startswith("10.48550/"))
    )


def _s(value: object) -> str | None:
    return None if value is None else str(value)


def _claim_only_diffs(
    ref: ParsedReference, doi_check: DoiCheck | None, doi_record: Work | None
) -> list[FieldDiff]:
    diffs = [
        FieldDiff(
            field="title",
            claimed=ref.title,
            actual=None,
            status="mismatch",
            note="No record with this title",
        ),
        FieldDiff(
            field="authors",
            claimed=format_authors_short(ref.authors) or None,
            actual=None,
            status="mismatch" if ref.authors else "missing",
        ),
        FieldDiff(
            field="year",
            claimed=_s(ref.year),
            actual=None,
            status="mismatch" if ref.year else "missing",
        ),
    ]
    if ref.doi:
        if doi_check and doi_check.resolves is False:
            diffs.append(
                FieldDiff(
                    field="doi",
                    claimed=ref.doi,
                    actual=None,
                    status="mismatch",
                    note="Not registered with doi.org",
                )
            )
        elif doi_record:
            diffs.append(
                FieldDiff(
                    field="doi",
                    claimed=ref.doi,
                    actual=doi_record.doi,
                    status="mismatch",
                    note=f'Resolves to a different paper: "{doi_record.title}"',
                )
            )
    return diffs


def _field_diffs(
    ref: ParsedReference,
    best: Work,
    same: list[Work],
    doi_check: DoiCheck | None,
    doi_record: Work | None,
) -> list[FieldDiff]:
    diffs: list[FieldDiff] = []
    versions = same or [best]

    # Title
    sim = best.title_similarity
    if sim >= TITLE_SAME:
        status, note = "match", None
    elif sim >= TITLE_MATCH:
        status, note = "minor", f"{sim:.0f}% similar; small wording differences"
    else:
        status, note = "mismatch", f"Only {sim:.0f}% similar to the real title"
    diffs.append(
        FieldDiff(field="title", claimed=ref.title, actual=best.title, status=status, note=note)
    )

    # Authors
    if ref.authors and best.authors:
        extra, missing = author_differences(ref.authors, best.authors)
        first_ok = first_author_matches(ref.authors, best.authors)
        if extra or not first_ok:
            notes = []
            if extra:
                notes.append("Not an author: " + ", ".join(extra))
            if not first_ok and not extra:
                notes.append("Author order differs")
            if missing and extra:
                notes.append("Real author(s) left out: " + ", ".join(missing[:4]))
            diffs.append(
                FieldDiff(
                    field="authors",
                    claimed=format_authors_short(ref.authors),
                    actual=format_authors_short(best.authors),
                    status="mismatch",
                    note="; ".join(notes),
                )
            )
        else:
            diffs.append(
                FieldDiff(
                    field="authors",
                    claimed=format_authors_short(ref.authors),
                    actual=format_authors_short(best.authors),
                    status="match",
                )
            )
    else:
        diffs.append(
            FieldDiff(
                field="authors",
                claimed=format_authors_short(ref.authors) or None,
                actual=format_authors_short(best.authors) or None,
                status="missing",
            )
        )

    # Year: accept any year carried by a version of the same work (preprint vs. proceedings).
    years = sorted({w.year for w in versions if w.year})
    if ref.year and years:
        if ref.year in years:
            diffs.append(
                FieldDiff(
                    field="year",
                    claimed=str(ref.year),
                    actual=str(ref.year),
                    status="match",
                    note=None
                    if len(years) == 1
                    else "Versions exist from " + ", ".join(map(str, years)),
                )
            )
        else:
            actual = best.year or years[0]
            delta = abs(ref.year - actual)
            note = f"Off by {delta} year{'s' if delta != 1 else ''}"
            status = "mismatch"
            only_preprints = all(_is_preprint_record(w) for w in versions if w.year)
            if only_preprints and 0 < ref.year - max(years) <= 2 and not is_preprint(ref.venue):
                # Indexes often hold only the arXiv version; the journal version is later.
                status = "minor"
                note = f"Only a {max(years)} preprint was found; the published version may be later"
            diffs.append(
                FieldDiff(
                    field="year",
                    claimed=str(ref.year),
                    actual=str(actual),
                    status=status,
                    note=note,
                )
            )
    else:
        diffs.append(
            FieldDiff(field="year", claimed=_s(ref.year), actual=_s(best.year), status="missing")
        )

    # Venue: informational only (preprints, abbreviations and proceedings names vary).
    venues = [w.venue for w in versions if w.venue]
    if ref.venue and venues:
        sims = [w.venue_similarity or 0 for w in versions if w.venue]
        if max(sims) >= 70 or is_preprint(ref.venue) or any(is_preprint(v) for v in venues):
            status = "match"
        else:
            status = "minor"
        diffs.append(
            FieldDiff(
                field="venue",
                claimed=ref.venue,
                actual=best.venue or venues[0],
                status=status,
                note="Venue names differ" if status == "minor" else None,
            )
        )
    else:
        diffs.append(
            FieldDiff(field="venue", claimed=ref.venue, actual=best.venue, status="missing")
        )

    # DOI
    if ref.doi:
        claimed = ref.doi.lower()
        if doi_check and doi_check.resolves is False:
            diffs.append(
                FieldDiff(
                    field="doi",
                    claimed=ref.doi,
                    actual=best.doi,
                    status="mismatch",
                    note="Not registered with doi.org",
                )
            )
        elif doi_record and doi_record.title_similarity < TITLE_RELATED:
            diffs.append(
                FieldDiff(
                    field="doi",
                    claimed=ref.doi,
                    actual=best.doi,
                    status="mismatch",
                    note=f'Resolves to a different paper: "{doi_record.title}"',
                )
            )
        else:
            same_doi = any((w.doi or "").lower() == claimed for w in versions) or bool(doi_record)
            diffs.append(
                FieldDiff(
                    field="doi",
                    claimed=ref.doi,
                    actual=best.doi or ref.doi,
                    status="match" if same_doi else "minor",
                    note=None
                    if same_doi
                    else "Resolves, but differs from the best matching record",
                )
            )
    elif best.doi:
        diffs.append(
            FieldDiff(
                field="doi", claimed=None, actual=best.doi, status="missing", note="Add the DOI"
            )
        )
    return diffs


def summarize(results: list[CheckResult]) -> Summary:
    """Counts plus an integrity score (verified = 1, mismatched = 0.5, others = 0)."""
    summary = Summary(total=len(results))
    for result in results:
        setattr(summary, result.status.value, getattr(summary, result.status.value) + 1)
    checked = summary.total - summary.unverifiable
    if checked:
        summary.integrity_score = round(
            100 * (summary.verified + 0.5 * summary.mismatched) / checked
        )
    return summary
