import io

import docx
import pytest

from phantomcite.extract import (
    ExtractionError,
    extract_references,
    find_bibliography,
    read_document,
    split_entries,
)
from phantomcite.pipeline import sample_text


def test_finds_last_references_heading():
    text = (
        "Intro mentions references in passing.\n\nReferences\n\n"
        "Doe, J. (2020). A title. Venue.\n\nAppendix A\nExtra material."
    )
    section, found = find_bibliography(text)
    assert found
    assert section.startswith("Doe, J.")
    assert "Extra material" not in section


@pytest.mark.parametrize("heading", ["Bibliography", "Works Cited", "REFERENCES:", "7. References"])
def test_heading_variants(heading):
    section, found = find_bibliography(f"Body.\n{heading}\nDoe, J. (2020). T. V.")
    assert found and section.startswith("Doe")


def test_split_bracket_numbered():
    section = '[1] A. Smith, "One," 2020.\n[2] B. Jones, "Two,"\n    in Proc. X, 2021.\n'
    entries = split_entries(section)
    assert entries == ['A. Smith, "One," 2020.', 'B. Jones, "Two," in Proc. X, 2021.']


def test_split_dot_numbered():
    entries = split_entries("1. Smith A. One. J. 2020.\n2. Jones B. Two. J. 2021.")
    assert len(entries) == 2


def test_split_one_per_line_and_wrapped_lines():
    section = (
        "Doe, J. (2020). A long title that wraps\n"
        "onto a second line. Journal, 1(2), 3-4.\n"
        "Roe, R. (2019). Another. Venue. https://doi.org/10.1000/xyz\n"
        "Poe, E. (2018). Third. Venue.\n"
    )
    entries = split_entries(section)
    assert len(entries) == 3
    assert entries[0].endswith("Journal, 1(2), 3-4.")


def test_pdf_hyphenation_is_repaired():
    entries = split_entries("Doe, J. (2020). Instruc-\ntion tuning works. Venue.")
    assert "Instruction tuning" in entries[0]


def test_sample_essay_extracts_14_references():
    refs, meta = extract_references(sample_text())
    assert meta["heading_found"]
    assert len(refs) == 14
    assert all(r.title for r in refs)
    assert [r.index for r in refs] == list(range(1, 15))


def test_no_heading_keeps_only_reference_like_paragraphs():
    text = (
        "In 2017, transformers changed NLP, as many papers show, and so on.\n\n"
        "Vaswani, A., & Shazeer, N. (2017). Attention is all you need. NeurIPS.\n\n"
        "He, K., Zhang, X. (2016). Deep residual learning. CVPR."
    )
    refs, meta = extract_references(text)
    assert not meta["heading_found"]
    assert [r.title for r in refs] == ["Attention is all you need", "Deep residual learning"]


def test_read_docx_roundtrip():
    document = docx.Document()
    document.add_paragraph("References")
    document.add_paragraph("Doe, J. (2020). A docx title. Venue.")
    buffer = io.BytesIO()
    document.save(buffer)
    text = read_document("essay.docx", buffer.getvalue())
    assert "A docx title" in text


def _tiny_pdf(text: str) -> bytes:
    """A minimal valid one-page PDF with a single line of text."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def test_read_pdf():
    text = read_document("paper.pdf", _tiny_pdf("Doe, J. (2020). PDF title. Venue."))
    assert "PDF title" in text


def test_read_broken_pdf_raises():
    with pytest.raises(ExtractionError):
        read_document("broken.pdf", b"%PDF-1.4 garbage")


def test_read_text_latin1():
    assert read_document("refs.txt", "Müller, K. (2020).".encode("latin-1")).startswith("Müller")


def test_numbered_entry_after_unnumbered_line_starts_new_entry():
    entries = split_entries(
        "Goodfellow, I. (2014). Generative adversarial nets. NeurIPS, 27.\n"
        '[2] T. Mikolov and K. Chen, "Efficient estimation," arXiv, 2013.'
    )
    assert len(entries) == 2
