"""Similarity measures used to decide whether a record is the cited work."""

from __future__ import annotations

from rapidfuzz import fuzz

from .models import ParsedReference, Person, Work
from .textutil import normalize_title, surname_key

VENUE_ALIASES: dict[str, tuple[str, ...]] = {
    "neurips": (
        "advances in neural information processing systems",
        "neurips",
        "nips",
        "neural information processing systems",
    ),
    "icml": ("international conference on machine learning", "icml"),
    "iclr": ("international conference on learning representations", "iclr"),
    "cvpr": ("computer vision and pattern recognition", "cvpr"),
    "iccv": ("international conference on computer vision", "iccv"),
    "eccv": ("european conference on computer vision", "eccv"),
    "naacl": ("north american chapter", "naacl"),
    "emnlp": ("empirical methods in natural language processing", "emnlp"),
    "tacl": ("transactions of the association for computational linguistics", "tacl"),
    "acl": ("annual meeting of the association for computational linguistics", "acl"),
    "jmlr": ("journal of machine learning research", "jmlr"),
    "aaai": ("aaai conference on artificial intelligence", "aaai"),
    "ijcai": ("international joint conference on artificial intelligence", "ijcai"),
    "pami": ("pattern analysis and machine intelligence", "pami"),
}
PREPRINT_MARKERS = ("arxiv", "corr", "biorxiv", "medrxiv", "ssrn", "preprint", "research square")

TITLE_SAME = 95.0  # at or above: same title (ignoring case/punctuation)
TITLE_MATCH = 88.0  # at or above: same work, maybe small wording differences
TITLE_RELATED = 70.0  # at or above: plausibly the same work with a garbled title


def title_similarity(claimed: str | None, actual: str | None) -> float:
    """0-100. Robust to case, punctuation, word order and a dropped subtitle."""
    a, b = normalize_title(claimed), normalize_title(actual)
    if not a or not b:
        return 0.0
    if a == b:
        return 100.0
    scores = [fuzz.ratio(a, b), 0.98 * fuzz.token_sort_ratio(a, b)]
    # "Adam" vs "Adam: A method for stochastic optimization" -> compare main titles.
    main_a = normalize_title((claimed or "").split(":")[0])
    main_b = normalize_title((actual or "").split(":")[0])
    if main_a and main_b and (main_a == a or main_b == b):
        scores.append(0.96 * fuzz.ratio(main_a, main_b))
    return round(max(scores), 1)


def _keys(people: list[Person]) -> list[str]:
    return [k for k in (surname_key(p.family) for p in people) if k]


def _same_surname(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) >= 5 and fuzz.ratio(a, b) >= 90)


def author_overlap(claimed: list[Person], actual: list[Person]) -> float | None:
    """Share of claimed surnames that really are authors of the work (0-1).

    Precision rather than Jaccard: "Vaswani et al." against eight real authors is a
    perfect 1.0, while inventing a co-author pulls the score down.
    """
    c_keys, a_keys = _keys(claimed), _keys(actual)
    if not c_keys or not a_keys:
        return None
    hits = sum(1 for c in c_keys if any(_same_surname(c, a) for a in a_keys))
    return round(hits / len(c_keys), 3)


def first_author_matches(claimed: list[Person], actual: list[Person]) -> bool | None:
    c_keys, a_keys = _keys(claimed), _keys(actual)
    if not c_keys or not a_keys:
        return None
    return _same_surname(c_keys[0], a_keys[0])


def author_differences(claimed: list[Person], actual: list[Person]) -> tuple[list[str], list[str]]:
    """(claimed names not on the paper, real authors missing from the claim)."""
    c_keys, a_keys = _keys(claimed), _keys(actual)
    extra = [
        p.family
        for p, k in zip(claimed, c_keys, strict=False)
        if not any(_same_surname(k, a) for a in a_keys)
    ]
    missing = [
        p.family
        for p, k in zip(actual, a_keys, strict=False)
        if not any(_same_surname(k, c) for c in c_keys)
    ]
    return extra, missing


def venue_key(venue: str | None) -> str:
    norm = normalize_title(venue)
    for key, aliases in VENUE_ALIASES.items():
        if any(alias in norm.split() if " " not in alias else alias in norm for alias in aliases):
            return key
    return norm


def is_preprint(venue: str | None) -> bool:
    norm = normalize_title(venue)
    return any(marker in norm for marker in PREPRINT_MARKERS)


def venue_similarity(claimed: str | None, actual: str | None) -> float | None:
    if not claimed or not actual:
        return None
    ka, kb = venue_key(claimed), venue_key(actual)
    if ka == kb:
        return 100.0
    return float(fuzz.token_set_ratio(normalize_title(claimed), normalize_title(actual)))


def score_candidate(ref: ParsedReference, work: Work) -> Work:
    """Fill the similarity fields of ``work`` and return it (0-100 combined score)."""
    work.title_similarity = title_similarity(ref.title, work.title) if ref.title else 0.0
    overlap = author_overlap(ref.authors, work.authors)
    work.author_overlap = overlap if overlap is not None else 0.0
    work.year_delta = abs(ref.year - work.year) if ref.year and work.year else None
    work.venue_similarity = venue_similarity(ref.venue, work.venue)

    author_part = 0.5 if overlap is None else overlap
    if work.year_delta is None:
        year_part = 0.5
    else:
        year_part = {0: 1.0, 1: 0.6, 2: 0.2}.get(work.year_delta, 0.0)
    venue_part = 0.5 if work.venue_similarity is None else work.venue_similarity / 100
    score = 0.6 * work.title_similarity + 25 * author_part + 10 * year_part + 5 * venue_part
    if work.via_doi and work.title_similarity >= TITLE_RELATED:
        score += 5
    work.score = round(min(score, 100.0), 1)
    return work


def is_same_work(ref: ParsedReference, work: Work) -> bool:
    """A strong title match whose authors (if known) are not contradicted."""
    if work.title_similarity < TITLE_MATCH:
        return False
    overlap = author_overlap(ref.authors, work.authors)
    first = first_author_matches(ref.authors, work.authors)
    return overlap is None or overlap >= 0.5 or bool(first)
