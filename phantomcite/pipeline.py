"""High-level API used by both the web server and the CLI."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from .cache import Cache
from .extract import extract_references
from .llm import llm_available, refine_with_llm
from .models import CheckResult, ParsedReference, Report
from .sources import Fetcher
from .verify import Verifier, summarize

DATA_DIR = Path(__file__).resolve().parent / "data"
SAMPLE_ESSAY = DATA_DIR / "sample_essay.txt"


def sample_text() -> str:
    return SAMPLE_ESSAY.read_text(encoding="utf-8")


def parse_text(text: str, use_llm: bool = False) -> tuple[list[ParsedReference], dict[str, Any]]:
    refs, meta = extract_references(text)
    meta["llm_used"] = False
    if use_llm and llm_available():
        refined = refine_with_llm(refs)
        meta["llm_used"] = any(r.parsed_by == "llm" for r in refined)
        refs = refined
    return refs, meta


def make_fetcher(mode: str = "live", cache: Cache | None = None) -> Fetcher:
    if mode in ("live", "offline") and cache is None:
        cache = Cache()
    return Fetcher(mode=mode, cache=cache if mode != "demo" else None)


async def stream_check(
    refs: list[ParsedReference], fetcher: Fetcher, concurrency: int = 4
) -> AsyncIterator[CheckResult]:
    verifier = Verifier(fetcher, concurrency=concurrency)
    async for result in verifier.check_all(refs):
        yield result


async def check_references(
    refs: list[ParsedReference], fetcher: Fetcher, concurrency: int = 4
) -> Report:
    results = [r async for r in stream_check(refs, fetcher, concurrency)]
    results.sort(key=lambda r: r.index)
    return Report(mode=fetcher.mode, summary=summarize(results), results=results)
