"""Turn an uploaded document or pasted text into a list of reference strings."""

from __future__ import annotations

import io
import re
from pathlib import Path

from .models import ParsedReference
from .parser import parse_reference
from .textutil import DOI_RE, collapse_ws

SUPPORTED_SUFFIXES = {".pdf", ".docx", ".txt", ".md", ".text", ".bib"}

_HEADING = re.compile(
    r"^\s*(?:[0-9IVX]+\.?\s+)?(references?(?:\s+list)?|bibliography|works\s+cited|"
    r"literature\s+cited|sources(?:\s+cited)?|cited\s+works|citations)\s*:?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_END_HEADING = re.compile(
    r"^\s*(?:[0-9A-Z]+\.?\s+)?(appendix|appendices|acknowledg(?:e)?ments?|supplementary|"
    r"author\s+contributions|footnotes)\b.*$",
    re.IGNORECASE | re.MULTILINE,
)
_BRACKET_MARKER = re.compile(r"^\s*\[\d{1,3}\]\s*", re.MULTILINE)
_NUMBER_MARKER = re.compile(r"^\s*\d{1,3}[.)]\s+(?=\S)", re.MULTILINE)
_ENTRY_START = re.compile(
    r"^(?:[A-ZÀ-ſ][\w'’\-]+(?:\s+[A-Z][\w'’\-]+)?,\s+[A-Z]"  # Surname, X
    r"|[A-Z]\.\s?(?:[A-Z]\.\s?)*[A-Z][\w'’\-]+"  # A. Surname
    r"|[A-Z][\w'’\-]+\s+[A-Z]{1,3}[,.]"  # Surname AB,
    r"|https?://|doi:|10\.\d{4,9}/"
    r"|\[\d{1,3}\]\s|\d{1,3}[.)]\s+[A-Z])"  # numbered entries
)
_YEAR = re.compile(r"\b(?:1[89]|20)\d{2}\b")


class ExtractionError(ValueError):
    """Raised when a document cannot be read."""


def read_document(filename: str, data: bytes) -> str:
    """Extract plain text from PDF, DOCX or text bytes."""
    suffix = Path(filename or "").suffix.lower()
    if suffix == ".pdf" or data[:5] == b"%PDF-":
        return _read_pdf(data)
    if suffix == ".docx" or data[:2] == b"PK":
        return _read_docx(data)
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExtractionError("Could not decode the file as text.")


def _read_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:  # pypdf raises a zoo of exception types
        raise ExtractionError(f"Could not read PDF: {exc}") from exc
    text = "\n".join(pages)
    if not text.strip():
        raise ExtractionError("The PDF has no extractable text (it may be a scanned image).")
    return text


def _read_docx(data: bytes) -> str:
    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Could not read DOCX: {exc}") from exc
    return "\n".join(p.text for p in document.paragraphs)


def find_bibliography(text: str) -> tuple[str, bool]:
    """Return (section text, heading_found).

    Uses the *last* "References"-style heading so that a mention of the word in the
    body does not hijack detection. Without a heading, the whole text is used when it
    already looks like a reference list.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    headings = list(_HEADING.finditer(text))
    if headings:
        section = text[headings[-1].end() :]
        end = _END_HEADING.search(section)
        if end:
            section = section[: end.start()]
        return section.strip(), True
    return text.strip(), False


def _join_lines(lines: list[str]) -> str:
    out = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if out.endswith("-") and line[:1].islower():
            out = out[:-1] + line  # de-hyphenate PDF line breaks
        else:
            out = f"{out} {line}" if out else line
    return collapse_ws(out)


def _looks_like_reference(chunk: str) -> bool:
    if len(chunk) < 20 or len(chunk) > 1200:
        return bool(DOI_RE.search(chunk)) and len(chunk) <= 1200
    has_year = bool(_YEAR.search(chunk))
    has_doi = bool(DOI_RE.search(chunk))
    has_names = bool(_ENTRY_START.match(chunk))
    return has_doi or (has_year and has_names and len(chunk) < 600)


def split_entries(section: str) -> list[str]:
    """Split a bibliography section into one string per entry."""
    if not section.strip():
        return []
    if len(_BRACKET_MARKER.findall(section)) >= 2:
        parts = _BRACKET_MARKER.split(section)
        return [e for e in (_join_lines(p.splitlines()) for p in parts) if e]
    if len(_NUMBER_MARKER.findall(section)) >= 2:
        parts = _NUMBER_MARKER.split(section)
        return [e for e in (_join_lines(p.splitlines()) for p in parts) if e]

    entries: list[str] = []
    blocks = [b for b in re.split(r"\n\s*\n", section) if b.strip()]
    for block in blocks:
        current: list[str] = []
        for line in block.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            previous = current[-1].rstrip() if current else ""
            starts_new = bool(_ENTRY_START.match(stripped)) and (
                previous.endswith((".", ")"))
                or bool(DOI_RE.search(previous))
                or bool(re.search(r"https?://\S+$", previous))
            )
            if current and starts_new:
                entries.append(_join_lines(current))
                current = []
            current.append(stripped)
        if current:
            entries.append(_join_lines(current))
    return [e for e in entries if e]


def extract_references(text: str) -> tuple[list[ParsedReference], dict]:
    """Full pipeline: locate the bibliography, split it, parse every entry."""
    section, heading_found = find_bibliography(text)
    entries = split_entries(section)
    if not heading_found:
        # Pasted essay without a heading: keep only paragraphs that look like references.
        entries = [e for e in entries if _looks_like_reference(e)]
    references = [parse_reference(entry, index=i + 1) for i, entry in enumerate(entries)]
    meta = {"heading_found": heading_found, "entries": len(entries)}
    return references, meta
