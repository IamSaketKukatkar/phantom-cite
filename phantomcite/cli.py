"""Command-line interface.

python -m phantomcite check refs.txt [--json] [--demo | --offline] [--llm]
python -m phantomcite check paper.pdf --apa corrected.txt --csv report.csv
python -m phantomcite serve --port 8103 [--demo]
python -m phantomcite record-fixture
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from . import __version__
from .cache import Cache
from .extract import ExtractionError, read_document
from .formatting import corrected_bibliography, report_csv, report_json
from .models import Report, Status
from .pipeline import DATA_DIR, check_references, make_fetcher, parse_text, sample_text
from .sources.http import DEMO_FIXTURE

_MARKS = {
    Status.VERIFIED: "OK ",
    Status.MISMATCHED: "MIS",
    Status.NOT_FOUND: "NOT",
    Status.DOI_BROKEN: "DOI",
    Status.UNVERIFIABLE: " ? ",
}


def _read_input(source: str) -> str:
    if source == "-":
        return sys.stdin.read()
    if source == "sample":
        return sample_text()
    path = Path(source)
    if not path.exists():
        raise SystemExit(f"error: {source} does not exist")
    try:
        return read_document(path.name, path.read_bytes())
    except ExtractionError as exc:
        raise SystemExit(f"error: {exc}") from exc


def _print_table(report: Report) -> None:
    for r in report.results:
        title = r.reference.title or r.reference.doi or r.reference.raw[:60]
        print(f"[{_MARKS[r.status]}] {r.index:>2}. {title[:72]}")
        print(f"         {r.summary}")
        for diff in r.diffs:
            if diff.status == "mismatch" and diff.actual:
                print(f"         - {diff.field}: {diff.claimed!s} -> {diff.actual}")
    s = report.summary
    score = "n/a" if s.integrity_score is None else f"{s.integrity_score:.0f}/100"
    print()
    print(
        f"{s.total} references | {s.verified} verified | {s.mismatched} mismatched | "
        f"{s.not_found} not found | {s.doi_broken} DOI broken | {s.unverifiable} unchecked"
    )
    print(f"Integrity score: {score}")


async def _check(args: argparse.Namespace) -> int:
    text = _read_input(args.source)
    refs, _meta = parse_text(text, use_llm=args.llm)
    if not refs:
        print("No references found.", file=sys.stderr)
        return 2
    mode = "demo" if args.demo else "offline" if args.offline else "live"
    async with make_fetcher(mode, Cache(args.cache) if args.cache else None) as fetcher:
        report = await check_references(refs, fetcher, concurrency=args.concurrency)

    if args.json:
        print(report_json(report))
    else:
        _print_table(report)
    if args.apa:
        Path(args.apa).write_text(corrected_bibliography(report), encoding="utf-8")
    if args.csv:
        Path(args.csv).write_text(report_csv(report), encoding="utf-8")
    if args.json_out:
        Path(args.json_out).write_text(report_json(report), encoding="utf-8")
    bad = report.summary.not_found + report.summary.doi_broken
    return 1 if (args.fail_on_fabricated and bad) else 0


async def _record_fixture(args: argparse.Namespace) -> int:
    """Run the sample live and save every response as the offline demo fixture."""
    refs, _ = parse_text(sample_text())
    cache = Cache(args.cache) if args.cache else Cache(":memory:")
    async with make_fetcher("live", cache) as fetcher:
        report = await check_references(refs, fetcher, concurrency=2)
        recorded = dict(sorted(fetcher.recorded.items()))
    out = Path(args.output)
    out.write_text(json.dumps(recorded, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    _print_table(report)
    print(f"\nRecorded {len(recorded)} responses to {out}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .server import create_app

    app = create_app(default_mode="demo" if args.demo else "live")
    print(f"Phantom Cite running at http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phantomcite", description="Catch fabricated references in a bibliography."
    )
    parser.add_argument("--version", action="version", version=f"phantomcite {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="check a reference list, essay, PDF or DOCX")
    check.add_argument("source", help="file path, '-' for stdin, or 'sample'")
    check.add_argument("--json", action="store_true", help="print the full JSON report")
    group = check.add_mutually_exclusive_group()
    group.add_argument("--demo", action="store_true", help="use the bundled offline fixture")
    group.add_argument("--offline", action="store_true", help="use cached responses only")
    check.add_argument(
        "--llm",
        action="store_true",
        help="LLM-assisted parsing for messy entries (see PHANTOMCITE_LLM_* in the README)",
    )
    check.add_argument("--apa", metavar="FILE", help="write the corrected APA bibliography")
    check.add_argument("--csv", metavar="FILE", help="write a CSV report")
    check.add_argument("--json-out", metavar="FILE", help="write the JSON report to a file")
    check.add_argument("--cache", metavar="PATH", help="SQLite cache path")
    check.add_argument("--concurrency", type=int, default=4)
    check.add_argument(
        "--fail-on-fabricated",
        action="store_true",
        help="exit 1 if any reference is not found or has a broken DOI",
    )

    serve = sub.add_parser("serve", help="run the web app")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8103)
    serve.add_argument("--demo", action="store_true", help="default the UI to offline demo mode")

    record = sub.add_parser("record-fixture", help="re-record the offline demo fixture")
    record.add_argument("--cache", metavar="PATH", help="reuse a SQLite cache of earlier lookups")
    record.add_argument(
        "--output",
        default=str(
            DEMO_FIXTURE if DEMO_FIXTURE.parent.exists() else DATA_DIR / "demo_fixture.json"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "check":
        return asyncio.run(_check(args))
    if args.command == "record-fixture":
        return asyncio.run(_record_fixture(args))
    return _serve(args)


if __name__ == "__main__":
    raise SystemExit(main())
