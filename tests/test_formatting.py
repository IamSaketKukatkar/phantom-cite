import csv
import io

from phantomcite.formatting import (
    apa_authors,
    corrected_bibliography,
    format_apa,
    report_csv,
    report_json,
)
from phantomcite.models import CheckResult, ParsedReference, Person, Report, Status, Work
from phantomcite.verify import summarize


def test_apa_name_initials():
    people = [
        Person(given="Ming-Wei", family="Chang"),
        Person(given="D. P.", family="Kingma"),
        Person(given="Kristina", family="Toutanova"),
    ]
    assert apa_authors(people) == "Chang, M.-W., Kingma, D. P., & Toutanova, K."


def test_apa_more_than_twenty_authors():
    people = [Person(given="A", family=f"Author{i}") for i in range(25)]
    text = apa_authors(people)
    assert ". . . Author24, A." in text and "Author19" not in text


def test_format_apa_entry():
    entry = format_apa(
        "Long short-term memory",
        [Person(given="Sepp", family="Hochreiter"), Person(given="Jürgen", family="Schmidhuber")],
        1997,
        "Neural Computation",
        "10.1162/neco.1997.9.8.1735",
    )
    assert entry == (
        "Hochreiter, S., & Schmidhuber, J. (1997). Long short-term memory. "
        "Neural Computation. https://doi.org/10.1162/neco.1997.9.8.1735"
    )


def _report():
    real = Work(
        source="crossref",
        title="Deep learning",
        year=2015,
        venue="Nature",
        doi="10.1038/nature14539",
        authors=[Person(given="Yann", family="LeCun")],
    )
    mismatched = CheckResult(
        index=1,
        reference=ParsedReference(
            index=1, raw="LeCun (2016). Deep learning.", title="Deep learning", year=2016
        ),
        status=Status.MISMATCHED,
        status_label="Mismatched",
        confidence=0.9,
        summary="year",
        best_match=real,
    )
    fake = CheckResult(
        index=2,
        reference=ParsedReference(index=2, raw="Fake, F. (2021). Made up.", title="Made up"),
        status=Status.NOT_FOUND,
        status_label="Not found",
        confidence=0.8,
        summary="none",
    )
    results = [mismatched, fake]
    return Report(summary=summarize(results), results=results)


def test_corrected_bibliography_uses_real_metadata_and_drops_fabricated():
    text = corrected_bibliography(_report())
    assert "LeCun, Y. (2015). Deep learning. Nature. https://doi.org/10.1038/nature14539" in text
    assert "Removed: no matching publication found" in text
    assert "[2] Fake, F. (2021). Made up." in text


def test_csv_and_json_exports():
    report = _report()
    rows = list(csv.DictReader(io.StringIO(report_csv(report))))
    assert rows[0]["status"] == "mismatched" and rows[0]["matched_year"] == "2015"
    assert rows[1]["matched_title"] == ""
    assert '"integrity_score": 25' in report_json(report)
