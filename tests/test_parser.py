import pytest

from phantomcite.parser import find_sentence_end, parse_authors, parse_reference


def families(ref):
    return [a.family for a in ref.authors]


def test_apa_full_entry():
    ref = parse_reference(
        "Vaswani, A., Shazeer, N., Parmar, N., Uszkoreit, J., Jones, L., Gomez, A. N., "
        "Kaiser, Ł., & Polosukhin, I. (2017). Attention is all you need. Advances in Neural "
        "Information Processing Systems, 30, 5998–6008."
    )
    assert ref.style == "apa"
    assert ref.title == "Attention is all you need"
    assert families(ref)[0] == "Vaswani" and families(ref)[-1] == "Polosukhin"
    assert "Kaiser" in families(ref)
    assert ref.year == 2017
    assert ref.venue == "Advances in Neural Information Processing Systems"
    assert ref.parse_confidence == 1.0


def test_apa_with_doi_url_and_question_mark_title():
    ref = parse_reference(
        "Bender, E. M., Gebru, T., McMillan-Major, A., & Shmitchell, S. (2021). On the dangers "
        "of stochastic parrots: Can language models be too big? In Proceedings of FAccT "
        "(pp. 610–623). https://doi.org/10.1145/3442188.3445922"
    )
    assert ref.title.endswith("too big?")
    assert ref.doi == "10.1145/3442188.3445922"
    assert families(ref) == ["Bender", "Gebru", "McMillan-Major", "Shmitchell"]
    assert ref.venue == "Proceedings of FAccT"


def test_ieee_numbered_quoted_title():
    ref = parse_reference(
        '[3] K. He, X. Zhang, S. Ren, and J. Sun, "Deep residual learning for image '
        'recognition," in Proc. IEEE Conf. Comput. Vis. Pattern Recognit. (CVPR), 2016, '
        "pp. 770–778, doi: 10.1109/CVPR.2016.90."
    )
    assert ref.style == "ieee"
    assert ref.title == "Deep residual learning for image recognition"
    assert families(ref) == ["He", "Zhang", "Ren", "Sun"]
    assert ref.year == 2016
    assert ref.doi == "10.1109/CVPR.2016.90"
    assert ref.venue.startswith("Proc. IEEE Conf.")


def test_mla_curly_quotes():
    ref = parse_reference(
        "Patel, Anika, and David Whitmore. “Emergent Self-Verification in Sparse "
        "Mixture-of-Experts Models.” Proceedings of ICML, 2022, pp. 1123-1135."
    )
    assert ref.style == "mla"
    assert ref.title == "Emergent Self-Verification in Sparse Mixture-of-Experts Models"
    assert families(ref) == ["Patel", "Whitmore"]
    assert ref.authors[0].given == "Anika"
    assert ref.year == 2022
    assert ref.venue == "Proceedings of ICML"


def test_vancouver():
    ref = parse_reference(
        "LeCun Y, Bengio Y, Hinton G. Deep learning. Nature. 2015;521(7553):436-44. "
        "doi:10.1038/nature14539"
    )
    assert ref.style == "vancouver"
    assert ref.title == "Deep learning"
    assert families(ref) == ["LeCun", "Bengio", "Hinton"]
    assert ref.year == 2015
    assert ref.venue == "Nature"
    assert ref.doi == "10.1038/nature14539"


def test_chicago_author_date():
    ref = parse_reference(
        "Jacob Devlin, Ming-Wei Chang, Kenton Lee, and Kristina Toutanova. 2019. BERT: "
        "Pre-training of deep bidirectional transformers for language understanding. In "
        "Proceedings of NAACL-HLT, pages 4171–4186."
    )
    assert ref.style == "chicago"
    assert ref.title.startswith("BERT: Pre-training")
    assert families(ref) == ["Devlin", "Chang", "Lee", "Toutanova"]
    assert ref.year == 2019
    assert ref.venue == "Proceedings of NAACL-HLT"


def test_harvard_et_al():
    ref = parse_reference(
        "Vaswani, A. et al. (2017) Attention is all you need. In: Advances in Neural "
        "Information Processing Systems 30. Curran Associates."
    )
    assert ref.title == "Attention is all you need"
    assert families(ref) == ["Vaswani"]
    assert ref.year == 2017


@pytest.mark.parametrize(
    "raw, doi",
    [
        ("https://doi.org/10.1109/CVPR.2016.90", "10.1109/CVPR.2016.90"),
        ("doi:10.1038/nature14539.", "10.1038/nature14539"),
        ("10.18653/v1/N19-1423", "10.18653/v1/N19-1423"),
    ],
)
def test_bare_doi(raw, doi):
    ref = parse_reference(raw)
    assert ref.doi == doi
    assert ref.title is None
    assert ref.style == "doi"


def test_arxiv_link_and_preprint_venue():
    ref = parse_reference(
        "Kingma, D. P., & Ba, J. (2015). Adam: A method for stochastic optimization. "
        "arXiv preprint arXiv:1412.6980."
    )
    assert ref.arxiv_id == "1412.6980"
    assert families(ref) == ["Kingma", "Ba"]
    assert ref.venue == "arXiv"

    bare = parse_reference("https://arxiv.org/abs/1706.03762v5")
    assert bare.arxiv_id == "1706.03762"
    assert bare.style == "url"


def test_long_author_list_with_ellipsis():
    ref = parse_reference(
        "Brown, T. B., Mann, B., Ryder, N., Subbiah, M., ... Amodei, D. (2020). Language "
        "models are few-shot learners. Advances in Neural Information Processing Systems, 33."
    )
    assert ref.title == "Language models are few-shot learners"
    assert families(ref) == ["Brown", "Mann", "Ryder", "Subbiah", "Amodei"]


def test_parse_authors_styles():
    assert [p.family for p in parse_authors("He, K., Zhang, X., & Sun, J.")] == [
        "He",
        "Zhang",
        "Sun",
    ]
    assert [p.family for p in parse_authors("A. Vaswani, N. Shazeer and I. Polosukhin")] == [
        "Vaswani",
        "Shazeer",
        "Polosukhin",
    ]
    assert [p.family for p in parse_authors("Ashish Vaswani and Noam Shazeer")] == [
        "Vaswani",
        "Shazeer",
    ]
    people = parse_authors("van der Maaten, L., & Hinton, G.")
    assert people[0].family == "van der Maaten"


def test_sentence_end_skips_initials_and_abbreviations():
    text = "Proc. IEEE Conf. A. B. Title here. Next"
    assert text[find_sentence_end(text) - 4 : find_sentence_end(text)] == "here"


def test_unparseable_entry_is_low_confidence():
    ref = parse_reference("see the notes above")
    assert ref.parse_confidence < 0.75
