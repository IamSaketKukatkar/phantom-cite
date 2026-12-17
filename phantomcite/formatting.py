"""Exports: APA 7 bibliography, CSV and JSON reports."""

from __future__ import annotations

import csv
import io
import re

from .models import CheckResult, Person, Report, Status


def _initials(given: str) -> str:
    """'Ashish' -> 'A.', 'Ming-Wei' -> 'M.-W.', 'D. P.' -> 'D. P.'"""
    parts = []
    for token in re.split(r"\s+", given.strip()):
        if not token:
            continue
        hyphenated = [p for p in token.split("-") if p]
        parts.append("-".join(f"{p[0].upper()}." for p in hyphenated))
    return " ".join(parts)


def apa_name(person: Person) -> str:
    initials = _initials(person.given)
    return f"{person.family}, {initials}" if initials else person.family


def apa_authors(people: list[Person]) -> str:
    names = [apa_name(p) for p in people]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) > 20:
        return ", ".join(names[:19]) + ", . . . " + names[-1]
    return ", ".join(names[:-1]) + ", & " + names[-1]


def format_authors_short(people: list[Person], limit: int = 6) -> str:
    """Compact display list: 'Vaswani, Shazeer, Parmar et al.'"""
    names = [p.family for p in people]
    if len(names) > limit:
        return ", ".join(names[:limit]) + " et al."
    return ", ".join(names)


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "?", "!")) else text + "."


def format_apa(
    title: str,
    authors: list[Person],
    year: int | None,
    venue: str | None,
    doi: str | None,
    url: str | None = None,
) -> str:
    parts = []
    author_text = apa_authors(authors)
    if author_text:
        parts.append(_sentence(author_text))
    parts.append(f"({year})." if year else "(n.d.).")
    parts.append(_sentence(title))
    if venue:
        parts.append(_sentence(venue))
    if doi:
        parts.append(f"https://doi.org/{doi}")
    elif url:
        parts.append(url)
    return " ".join(parts)


def corrected_entry(result: CheckResult) -> str | None:
    """The APA entry built from the *real* metadata, or None when there is none."""
    work = result.best_match
    if work is None or result.status in (Status.NOT_FOUND, Status.UNVERIFIABLE):
        return None
    return format_apa(work.title, work.authors, work.year, work.venue, work.doi, work.url)


def corrected_bibliography(report: Report) -> str:
    entries: list[str] = []
    dropped: list[CheckResult] = []
    unchecked: list[CheckResult] = []
    for result in report.results:
        entry = corrected_entry(result)
        if entry:
            entries.append(entry)
        elif result.status == Status.UNVERIFIABLE:
            unchecked.append(result)
        else:
            dropped.append(result)
    lines = ["References", ""]
    lines += sorted(entries, key=lambda e: e.lower())
    if unchecked:
        lines += ["", "Not checked (kept as written)", ""]
        lines += [r.reference.raw for r in unchecked]
    if dropped:
        lines += ["", "Removed: no matching publication found (likely fabricated)", ""]
        lines += [f"[{r.index}] {r.reference.raw}" for r in dropped]
    return "\n".join(lines) + "\n"


CSV_FIELDS = [
    "index",
    "status",
    "confidence",
    "summary",
    "claimed_title",
    "claimed_authors",
    "claimed_year",
    "claimed_venue",
    "claimed_doi",
    "matched_title",
    "matched_authors",
    "matched_year",
    "matched_venue",
    "matched_doi",
    "matched_link",
    "issues",
]


def report_csv(report: Report) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for r in sorted(report.results, key=lambda x: x.index):
        ref, work = r.reference, r.best_match
        writer.writerow(
            {
                "index": r.index,
                "status": r.status.value,
                "confidence": r.confidence,
                "summary": r.summary,
                "claimed_title": ref.title or "",
                "claimed_authors": "; ".join(p.display for p in ref.authors),
                "claimed_year": ref.year or "",
                "claimed_venue": ref.venue or "",
                "claimed_doi": ref.doi or "",
                "matched_title": work.title if work else "",
                "matched_authors": "; ".join(p.display for p in work.authors) if work else "",
                "matched_year": (work.year or "") if work else "",
                "matched_venue": (work.venue or "") if work else "",
                "matched_doi": (work.doi or "") if work else "",
                "matched_link": (work.link or "") if work else "",
                "issues": "; ".join(
                    f"{d.field}: {d.note or 'differs'}" for d in r.diffs if d.status == "mismatch"
                ),
            }
        )
    return buffer.getvalue()


def report_json(report: Report) -> str:
    return report.model_dump_json(indent=2)
