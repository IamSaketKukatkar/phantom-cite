"""Rule-based parser for a single bibliography entry.

Handles the shapes that cover the vast majority of real reference lists:

* APA / Harvard   ``Vaswani, A., & Shazeer, N. (2017). Title. Venue, 30, 1-11.``
* Chicago / ACL   ``Ashish Vaswani and Noam Shazeer. 2017. Title. In Venue.``
* IEEE            ``[1] A. Vaswani and N. Shazeer, "Title," in Proc. Venue, 2017.``
* MLA             ``Vaswani, Ashish, et al. "Title." Venue, 2017, pp. 1-11.``
* Vancouver       ``Vaswani A, Shazeer N. Title. Venue. 2017;30:1-11.``
* Bare DOIs, doi.org URLs and arXiv links.

Each strategy is a small, testable function; :func:`parse_reference` picks the first
one whose structural anchor (quoted title, parenthesised year, ...) is present.
"""

from __future__ import annotations

import re

from .models import ParsedReference, Person
from .textutil import ARXIV_RE, DOI_RE, URL_RE, clean_doi, collapse_ws

# ---------------------------------------------------------------------------
# Name patterns
# ---------------------------------------------------------------------------
_UPPER = "A-Z\u00c0-\u00de\u0100-\u017f"
_NAME = rf"[{_UPPER}][A-Za-z\u00c0-\u024f'\u2019\-]+"
_PARTICLE = r"(?:(?:van|von|de|der|den|da|di|du|del|la|le|al|bin|ibn)\s+)"
_SURNAME = rf"{_PARTICLE}*{_NAME}"
_INITIALS = rf"[{_UPPER}]\.(?:\s?-?[{_UPPER}]\.)*"

_APA_AUTHOR = re.compile(rf"({_SURNAME}),\s+({_INITIALS})")
_IEEE_AUTHOR = re.compile(rf"({_INITIALS})\s*({_SURNAME})")
_VANCOUVER_AUTHOR = re.compile(rf"({_SURNAME})\s+([A-Z]{{1,3}})\b(?=\s*[,.;]|\s*$)")
_VANCOUVER_BLOCK = re.compile(rf"^((?:{_SURNAME}\s+[A-Z]{{1,3}}(?:,\s*|\.\s+|;\s*)|et al\.?\s*)+)")

_MARKER = re.compile(r"^\s*(?:\[\d{1,3}\]|\d{1,3}[.)])\s+")
_PAREN_YEAR = re.compile(r"\((\d{4})[a-z]?(?:,\s*[A-Za-z][A-Za-z .]*)?\)|\((n\.\s?d\.)\)")
_DOTTED_YEAR = re.compile(r"(?<=[.,])\s+(\d{4})[a-z]?\.\s+")
_ANY_YEAR = re.compile(r"(?<![\d/.:-])(1[89]\d{2}|20\d{2})(?![\d/])")
_QUOTED = re.compile(r"\"([^\"]{6,}?)\"")

_ABBREVIATIONS = {
    "al",
    "vol",
    "no",
    "nos",
    "pp",
    "p",
    "ed",
    "eds",
    "proc",
    "conf",
    "int",
    "intl",
    "j",
    "trans",
    "vs",
    "e.g",
    "i.e",
    "jr",
    "sr",
    "inc",
    "st",
    "dept",
    "univ",
    "u.s",
    "assoc",
    "comput",
    "natl",
    "acad",
    "sci",
    "rev",
    "lett",
    "symp",
    "workshop",
    "mach",
    "learn",
    "res",
    "eng",
    "phys",
    "chem",
    "biol",
    "med",
    "ann",
    "am",
    "soc",
    "ieee",
}


def _normalize_entry(raw: str) -> str:
    text = raw.replace("“", '"').replace("”", '"').replace("„", '"')
    text = text.replace("‘", "'").replace("’", "'").replace(" ", " ")
    text = text.replace("–", "-").replace("—", "-")
    return collapse_ws(text)


_VENUE_ABBREVIATIONS = _ABBREVIATIONS | {
    "vis",
    "recognit",
    "process",
    "syst",
    "neural",
    "inf",
    "intell",
    "artif",
    "lang",
    "linguist",
    "stat",
    "appl",
    "anal",
    "math",
    "theor",
    "found",
    "softw",
    "netw",
    "commun",
    "electron",
    "technol",
    "inform",
    "manag",
    "psychol",
    "educ",
    "proceedings",
}


def find_sentence_end(text: str, abbreviations: set[str] = _ABBREVIATIONS) -> int:
    """Index of the punctuation mark that ends the first sentence (or ``len(text)``).

    Skips periods that belong to author initials ("A.") and common abbreviations
    ("Proc.", "et al."), which are the usual traps when splitting references.
    """
    for match in re.finditer(r"[.?!](?=\s|$)", text):
        i = match.start()
        if text[i] == ".":
            word = re.search(r"([A-Za-z.]+)$", text[:i])
            token = word.group(1).lower() if word else ""
            if len(token) == 1 and text[i - 1].isupper():
                continue
            if token in abbreviations:
                continue
        return i
    return len(text)


def _split_sentences(text: str) -> list[str]:
    parts: list[str] = []
    rest = text.strip()
    while rest:
        end = find_sentence_end(rest)
        piece = rest[: end + 1] if end < len(rest) and rest[end] in "?!" else rest[:end]
        piece = piece.strip(" .")
        if piece:
            parts.append(piece)
        rest = rest[end + 1 :].strip()
    return parts


# ---------------------------------------------------------------------------
# Authors
# ---------------------------------------------------------------------------
def _coverage(matches: list[re.Match[str]], text: str) -> float:
    covered = sum(len(m.group(0)) for m in matches)
    meaningful = len(re.sub(r"[\s,;&.]|and", "", text)) or 1
    covered_meaningful = sum(len(re.sub(r"[\s,;&.]", "", m.group(0))) for m in matches)
    return min(1.0, covered_meaningful / meaningful) if covered else 0.0


def parse_authors(text: str) -> list[Person]:
    """Parse an author string in any of the supported styles into people."""
    s = text.strip()
    s = re.sub(r"\(eds?\.?\)", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\bet\s+al\.?", "", s)
    s = s.replace("…", ",").replace("...", ",")
    s = re.sub(r"\s*&\s*", ", ", s)
    s = re.sub(r",?\s+and\s+", ", ", s)
    s = re.sub(r",\s*,", ",", collapse_ws(s)).strip(" ,;")
    if not s.strip("."):
        return []

    strategies = [
        (_APA_AUTHOR, lambda m: Person(given=m.group(2).strip(), family=m.group(1))),
        (_IEEE_AUTHOR, lambda m: Person(given=m.group(1).strip(), family=m.group(2))),
        (
            _VANCOUVER_AUTHOR,
            lambda m: Person(given=" ".join(f"{c}." for c in m.group(2)), family=m.group(1)),
        ),
    ]
    best: tuple[float, list[Person]] = (0.0, [])
    for pattern, build in strategies:
        matches = list(pattern.finditer(s))
        if not matches:
            continue
        cov = _coverage(matches, s)
        if cov > best[0]:
            best = (cov, [build(m) for m in matches])
    if best[0] >= 0.7:
        return best[1]

    # Full names: "Patel, Anika, David Whitmore" (MLA) or "Ashish Vaswani, Noam Shazeer".
    chunks = [c.strip(" .") for c in re.split(r"[;,]", s) if c.strip(" .")]
    people: list[Person] = []
    if (
        len(chunks) >= 2
        and len(chunks[0].split()) == 1
        and 1 <= len(chunks[1].split()) <= 2
        and not re.search(r"\s", chunks[0])
    ):
        people.append(Person(given=chunks[1], family=chunks[0]))
        chunks = chunks[2:]
    for chunk in chunks:
        words = chunk.split()
        if not words or len(words) > 5 or not words[-1][:1].isupper():
            continue
        people.append(Person(given=" ".join(words[:-1]), family=words[-1]))
    return people


# ---------------------------------------------------------------------------
# Venue / year helpers
# ---------------------------------------------------------------------------
_VENUE_CUT = re.compile(
    r",\s*(?:vol\.?\s*|volume\s*|no\.?\s*|pp\.?\s*|pages?\s*)?\d"
    r"|\s\d+\s*\("
    r"|\(pp\."
    r"|,\s*pp\."
    r"|;\s*\d"
    r"|,\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b"
)


def extract_venue(rest: str) -> str | None:
    text = rest.strip(" .,;")
    text = re.sub(r"^(?:in:?\s+)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^.*?\((?:eds?\.?)\),?\s*", "", text, flags=re.IGNORECASE)
    cut = _VENUE_CUT.search(text)
    end = min(cut.start() if cut else len(text), find_sentence_end(text, _VENUE_ABBREVIATIONS))
    venue = text[:end]
    venue = venue.strip(" .,;:")
    if not venue or _ANY_YEAR.fullmatch(venue) or len(venue) < 2:
        return None
    return venue


def _first_year(*texts: str) -> int | None:
    for text in texts:
        if not text:
            continue
        match = _ANY_YEAR.search(text)
        if match:
            return int(match.group(1))
    return None


def _clean_title(title: str | None) -> str | None:
    if not title:
        return None
    title = title.strip().strip('"').strip()
    title = re.sub(r"\s*\[(?:online|internet|preprint)\]\s*$", "", title, flags=re.IGNORECASE)
    title = title.rstrip(" ,.;:")
    return title if len(title) >= 3 else None


def _looks_like_initials_first(text: str) -> bool:
    return bool(re.match(rf"\s*{_INITIALS}\s*{_NAME}", text))


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def parse_reference(raw: str, index: int = 0) -> ParsedReference:
    """Parse one bibliography entry into its claimed fields."""
    text = _MARKER.sub("", _normalize_entry(raw))

    doi_match = DOI_RE.search(text)
    doi = clean_doi(doi_match.group(1)) if doi_match else None
    arxiv_match = ARXIV_RE.search(text)
    arxiv_id = arxiv_match.group(1) if arxiv_match else None
    if doi and doi.lower().startswith("10.48550/arxiv."):
        arxiv_id = arxiv_id or doi.split(".", 2)[-1]
    url = next((u.rstrip(".,;)") for u in URL_RE.findall(text) if "doi.org" not in u), None)

    body = URL_RE.sub(" ", text)
    body = re.sub(r"\bdoi:\s*\S+", " ", body, flags=re.IGNORECASE)
    body = DOI_RE.sub(" ", body)
    body = re.sub(
        r"arXiv preprint\s+arXiv:\s*\S+|arXiv:\s*\d{4}\.\d{4,5}(?:v\d+)?",
        " arXiv ",
        body,
        flags=re.IGNORECASE,
    )
    body = re.sub(
        r"\b(?:Retrieved from|Available (?:at|from):?|\[Online\]\.?|Accessed:?[^.]*\.?|URL:?)",
        " ",
        body,
        flags=re.IGNORECASE,
    )
    body = collapse_ws(body).strip(" .,;")

    ref = ParsedReference(index=index, raw=raw.strip(), doi=doi, url=url, arxiv_id=arxiv_id)

    if len(re.sub(r"[^A-Za-z]", "", body)) < 8:
        ref.style = "doi" if doi else ("url" if url or arxiv_id else "unknown")
        ref.parse_confidence = 0.6 if (doi or arxiv_id) else 0.0
        return ref

    authors_str = ""
    title: str | None = None
    venue: str | None = None
    year: int | None = None

    quoted = _QUOTED.search(body)
    paren_year = _PAREN_YEAR.search(body)
    dotted_year = _DOTTED_YEAR.search(body)

    if quoted:
        before, after = body[: quoted.start()], body[quoted.end() :]
        authors_str = before.strip(" ,.")
        title = quoted.group(1)
        venue = extract_venue(after)
        year = _first_year(after, before)
        ref.style = "ieee" if _looks_like_initials_first(before) else "mla"
    elif paren_year and len(body) - paren_year.end() > 10:
        authors_str = body[: paren_year.start()]
        year = int(paren_year.group(1)) if paren_year.group(1) else None
        rest = body[paren_year.end() :].lstrip(" .:,")
        end = find_sentence_end(rest)
        title = rest[: end + 1] if end < len(rest) and rest[end] in "?!" else rest[:end]
        venue = extract_venue(rest[end + 1 :])
        ref.style = "apa"
    elif dotted_year and len(body) - dotted_year.end() > 10:
        authors_str = body[: dotted_year.start()]
        year = int(dotted_year.group(1))
        rest = body[dotted_year.end() :]
        end = find_sentence_end(rest)
        title = rest[: end + 1] if end < len(rest) and rest[end] in "?!" else rest[:end]
        venue = extract_venue(rest[end + 1 :])
        ref.style = "chicago"
    else:
        vancouver = _VANCOUVER_BLOCK.match(body)
        if vancouver:
            authors_str = vancouver.group(1)
            parts = _split_sentences(body[vancouver.end() :])
            ref.style = "vancouver"
        else:
            parts = _split_sentences(body)
            authors_str = parts.pop(0) if len(parts) >= 2 else ""
            ref.style = "generic"
        title = parts[0] if parts else None
        remainder = ". ".join(parts[1:])
        venue = extract_venue(remainder) if remainder else None
        year = _first_year(remainder, authors_str)

    authors = parse_authors(authors_str) if authors_str else []
    # If the "authors" segment did not look like names, it was probably the title.
    if authors_str and not authors and not title:
        title = authors_str

    ref.title = _clean_title(title)
    ref.authors = authors
    ref.year = year
    if venue and ref.title and venue.lower() == ref.title.lower():
        venue = None
    if not venue and arxiv_id:
        venue = "arXiv"
    ref.venue = venue
    ref.parse_confidence = round(
        0.5 * bool(ref.title) + 0.25 * bool(ref.authors) + 0.25 * bool(ref.year), 2
    )
    return ref
