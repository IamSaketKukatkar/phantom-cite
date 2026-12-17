from phantomcite.matching import (
    author_overlap,
    is_preprint,
    score_candidate,
    title_similarity,
    venue_key,
    venue_similarity,
)
from phantomcite.models import ParsedReference, Person, Work


def P(family, given=""):
    return Person(given=given, family=family)


def test_title_similarity_ignores_case_and_punctuation():
    assert title_similarity("Attention is all you need", "Attention Is All You Need.") == 100


def test_title_similarity_handles_dropped_subtitle():
    assert title_similarity("Adam", "Adam: A Method for Stochastic Optimization") >= 90


def test_title_similarity_rejects_different_titles():
    assert title_similarity("Deep learning", "Deep learning for protein folding at scale") < 70
    assert title_similarity("Calibrated reward modeling", "Attention is all you need") < 40


def test_author_overlap_is_precision_of_claimed_names():
    real = [P("Vaswani"), P("Shazeer"), P("Parmar"), P("Uszkoreit")]
    assert author_overlap([P("Vaswani")], real) == 1.0  # "Vaswani et al."
    assert (
        author_overlap([P("Hochreiter"), P("Bengio")], [P("Hochreiter"), P("Schmidhuber")]) == 0.5
    )
    assert author_overlap([], real) is None


def test_author_overlap_tolerates_diacritics():
    assert author_overlap([P("Schmidhuber"), P("Kaiser")], [P("Schmidhüber"), P("Kaiser")]) == 1.0


def test_venue_aliases():
    assert venue_key("NeurIPS") == venue_key("Advances in Neural Information Processing Systems 30")
    assert venue_key("Proceedings of NAACL-HLT") == "naacl"
    assert (
        venue_similarity("CVPR", "2016 IEEE Conference on Computer Vision and Pattern Recognition")
        == 100
    )
    assert is_preprint("arXiv preprint") and not is_preprint("Nature")


def test_authors_break_ties_between_same_titles():
    ref = ParsedReference(
        index=1,
        raw="",
        title="Deep learning",
        authors=[P("LeCun"), P("Bengio"), P("Hinton")],
        year=2016,
        venue="Nature",
    )
    nature = Work(
        source="crossref",
        title="Deep learning",
        year=2015,
        venue="Nature",
        authors=[P("LeCun"), P("Bengio"), P("Hinton")],
    )
    book = Work(
        source="crossref",
        title="Deep Learning",
        year=2016,
        venue="MIT Press",
        authors=[P("Goodfellow"), P("Bengio"), P("Courville")],
    )
    assert score_candidate(ref, nature).score > score_candidate(ref, book).score
