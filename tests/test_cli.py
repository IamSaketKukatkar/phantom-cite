import json

import pytest

from phantomcite.cli import main


def test_check_json_demo(tmp_path, capsys, router):
    refs = tmp_path / "refs.txt"
    refs.write_text(
        "Hochreiter, S., & Bengio, Y. (1997). Long short-term memory. Neural Computation, "
        "9(8), 1735-1780.\n"
        "Nakamura, K., & Thompson, R. (2021). Calibrated reward modeling for scalable oversight "
        "in large language models. Journal of Machine Learning Research, 22(14), 1-38.\n"
    )
    assert main(["check", str(refs), "--json", "--demo"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [r["status"] for r in report["results"]] == ["mismatched", "not_found"]


def test_check_sample_table_and_exports(tmp_path, capsys, router):
    apa, csv_path = tmp_path / "apa.txt", tmp_path / "r.csv"
    code = main(
        [
            "check",
            "sample",
            "--demo",
            "--apa",
            str(apa),
            "--csv",
            str(csv_path),
            "--fail-on-fabricated",
        ]
    )
    out = capsys.readouterr().out
    assert code == 1  # fabricated references present
    assert "Integrity score: 68/100" in out
    assert "[MIS]" in out and "[NOT]" in out and "[DOI]" in out
    assert apa.read_text().startswith("References")
    assert csv_path.read_text().count("\n") == 15


def test_check_reports_missing_file():
    with pytest.raises(SystemExit, match="does not exist"):
        main(["check", "does-not-exist.txt"])
