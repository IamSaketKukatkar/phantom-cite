"""The bundled offline fixture must reproduce the documented demo verdicts."""

from phantomcite.models import Status
from phantomcite.pipeline import check_references, make_fetcher, parse_text, sample_text

EXPECTED = {
    1: Status.VERIFIED,  # GPT-3
    2: Status.VERIFIED,  # Christiano et al.
    3: Status.VERIFIED,  # BERT (DOI)
    4: Status.VERIFIED,  # ResNet (DOI)
    5: Status.MISMATCHED,  # LSTM with Bengio instead of Schmidhuber
    6: Status.VERIFIED,  # Adam (arXiv)
    7: Status.MISMATCHED,  # Deep learning, 2016 instead of 2015
    8: Status.VERIFIED,  # TruthfulQA (DOI)
    9: Status.NOT_FOUND,  # fabricated
    10: Status.DOI_BROKEN,  # fabricated, with an invented DOI
    11: Status.VERIFIED,  # InstructGPT
    12: Status.MISMATCHED,  # Dropout, 2012 instead of 2014
    13: Status.VERIFIED,  # Attention is all you need
    14: Status.NOT_FOUND,  # fabricated
}


async def test_sample_essay_in_offline_demo_mode(router):
    refs, _ = parse_text(sample_text())
    async with make_fetcher("demo") as fetcher:
        report = await check_references(refs, fetcher)
    assert {r.index: r.status for r in report.results} == EXPECTED
    assert router.calls.call_count == 0  # nothing left the machine
    s = report.summary
    assert (s.total, s.verified, s.mismatched, s.not_found, s.doi_broken) == (14, 8, 3, 2, 1)
    assert s.integrity_score == 68
    lstm = report.results[4]
    assert lstm.best_match.doi == "10.1162/neco.1997.9.8.1735"
