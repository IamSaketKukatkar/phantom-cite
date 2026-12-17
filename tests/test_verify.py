import httpx

from phantomcite.models import Status
from phantomcite.parser import parse_reference
from phantomcite.verify import Verifier, summarize


async def check(fetcher, raw):
    return await Verifier(fetcher).check(parse_reference(raw, index=1))


def diff(result, field):
    return next(d for d in result.diffs if d.field == field)


async def test_verified_reference(scholar, live_fetcher):
    r = await check(
        live_fetcher,
        "Vaswani, A., Shazeer, N., & Parmar, N. (2017). Attention is "
        "all you need. Advances in Neural Information Processing Systems, 30.",
    )
    assert r.status == Status.VERIFIED
    assert r.best_match.title == "Attention Is All You Need"
    assert r.confidence >= 0.9
    assert all(d.status in ("match", "missing") for d in r.diffs)


async def test_wrong_year_is_mismatched(scholar, live_fetcher):
    r = await check(
        live_fetcher,
        "LeCun, Y., Bengio, Y., & Hinton, G. (2016). Deep learning. Nature, 521(7553), 436-444.",
    )
    assert r.status == Status.MISMATCHED
    year = diff(r, "year")
    assert (year.claimed, year.actual, year.status) == ("2016", "2015", "mismatch")
    # The Goodfellow *book* titled "Deep Learning" (2016) must not win.
    assert r.best_match.doi == "10.1038/nature14539"


async def test_wrong_author_is_mismatched(scholar, live_fetcher):
    r = await check(
        live_fetcher,
        "Hochreiter, S., & Bengio, Y. (1997). Long short-term memory. "
        "Neural Computation, 9(8), 1735-1780.",
    )
    assert r.status == Status.MISMATCHED
    authors = diff(r, "authors")
    assert authors.status == "mismatch"
    assert "Bengio" in authors.note and "Schmidhuber" in authors.note


async def test_fabricated_reference_not_found(scholar, live_fetcher):
    r = await check(
        live_fetcher,
        "Nakamura, K., & Thompson, R. (2021). Calibrated reward "
        "modeling for scalable oversight. Journal of Machine Learning Research, 22.",
    )
    assert r.status == Status.NOT_FOUND
    assert r.best_match is None
    assert r.confidence >= 0.5


async def test_broken_doi(scholar, live_fetcher):
    r = await check(
        live_fetcher,
        "Okafor, B. (2023). Recursive preference distillation. TACL, "
        "11, 402-419. https://doi.org/10.1162/tacl_a_99412",
    )
    assert r.status == Status.DOI_BROKEN
    assert r.doi_check.resolves is False
    assert diff(r, "doi").status == "mismatch"


async def test_broken_doi_on_real_paper_suggests_real_doi(scholar, live_fetcher):
    r = await check(
        live_fetcher,
        "He, K., Zhang, X., Ren, S., & Sun, J. (2016). Deep residual "
        "learning for image recognition. CVPR. https://doi.org/10.1109/cvpr.2016.99999",
    )
    assert r.status == Status.DOI_BROKEN
    assert "10.1109/cvpr.2016.90" in r.summary


async def test_doi_pointing_to_another_paper(scholar, live_fetcher):
    r = await check(
        live_fetcher,
        "Smith, J. (2019). Quantum gradient folding in transformer "
        "ensembles. Nature, 5, 1-2. https://doi.org/10.1038/nature14539",
    )
    assert r.status == Status.NOT_FOUND
    assert "different paper" in r.summary


async def test_correct_doi_verifies(scholar, live_fetcher):
    r = await check(
        live_fetcher,
        "He, K., Zhang, X., Ren, S., & Sun, J. (2016). Deep residual "
        "learning for image recognition. In Proc. CVPR. doi:10.1109/CVPR.2016.90",
    )
    assert r.status == Status.VERIFIED
    assert r.doi_check.resolves is True
    assert diff(r, "doi").status == "match"


async def test_bare_doi_resolves_to_metadata(scholar, live_fetcher):
    r = await check(live_fetcher, "https://doi.org/10.1162/neco.1997.9.8.1735")
    assert r.status == Status.VERIFIED
    assert r.best_match.title == "Long Short-Term Memory"


async def test_network_down_is_unverifiable(router, live_fetcher):
    router.route().mock(side_effect=httpx.ConnectError("offline"))
    r = await check(live_fetcher, "Vaswani, A. (2017). Attention is all you need. NeurIPS.")
    assert r.status == Status.UNVERIFIABLE
    assert r.errors


async def test_entry_without_title_or_doi(live_fetcher):
    r = await check(live_fetcher, "ibid.")
    assert r.status == Status.UNVERIFIABLE


async def test_check_all_streams_every_reference(scholar, live_fetcher):
    refs = [
        parse_reference("Vaswani, A. (2017). Attention is all you need. NeurIPS.", 1),
        parse_reference("Doe, J. (2020). A paper nobody wrote about nothing. Venue.", 2),
    ]
    results = [r async for r in Verifier(live_fetcher).check_all(refs)]
    assert sorted(r.index for r in results) == [1, 2]
    summary = summarize(results)
    assert (summary.verified, summary.not_found, summary.integrity_score) == (1, 1, 50)


def test_integrity_score_ignores_unverifiable():
    from phantomcite.models import CheckResult, ParsedReference

    def res(status):
        ref = ParsedReference(index=1, raw="x")
        return CheckResult(
            index=1, reference=ref, status=status, status_label="", confidence=0, summary=""
        )

    s = summarize([res(Status.VERIFIED), res(Status.MISMATCHED), res(Status.UNVERIFIABLE)])
    assert s.integrity_score == 75
    assert summarize([res(Status.UNVERIFIABLE)]).integrity_score is None


async def test_same_title_by_unrelated_authors_is_not_a_match(router, live_fetcher):
    from conftest import FakeScholar, FakeWork

    FakeScholar(
        works=[
            FakeWork(
                "10.1/ja",
                "GAN (Generative Adversarial Nets)",
                [("Junji", "Sato")],
                2017,
                "Journal of Fuzzy Systems",
            )
        ]
    ).install(router)
    r = await check(
        live_fetcher,
        "Goodfellow, I., & Bengio, Y. (2014). Generative adversarial "
        "nets. Advances in Neural Information Processing Systems, 27.",
    )
    assert r.status == Status.NOT_FOUND
    assert "different work shares the title" in r.summary


async def test_published_year_after_preprint_is_tolerated(router, live_fetcher):
    from conftest import FakeScholar, FakeWork

    FakeScholar(
        works=[
            FakeWork(
                "10.48550/arxiv.1910.10683",
                "Exploring the limits of transfer learning",
                [("Colin", "Raffel"), ("Noam", "Shazeer")],
                2019,
                "arXiv",
            )
        ]
    ).install(router)
    r = await check(
        live_fetcher,
        "Raffel, C., & Shazeer, N. (2020). Exploring the limits of "
        "transfer learning. Journal of Machine Learning Research, 21, 1-67.",
    )
    assert r.status == Status.VERIFIED
    assert diff(r, "year").status == "minor"


async def test_year_window_query_is_sent_to_openalex(scholar, live_fetcher):
    await check(live_fetcher, "Vaswani, A. (2017). Attention is all you need. NeurIPS.")
    assert any("publication_year%3A2016-2018" in c for c in scholar.calls)
