"""FastAPI app: JSON/NDJSON API plus the static single-page UI."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .cache import Cache
from .extract import SUPPORTED_SUFFIXES, ExtractionError, read_document
from .formatting import corrected_bibliography, report_csv, report_json
from .llm import llm_available
from .models import Report
from .pipeline import parse_text, sample_text, stream_check
from .sources import Fetcher
from .sources.http import DEMO_FIXTURE
from .verify import summarize

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_TEXT_CHARS = 400_000
MAX_REFERENCES = 200


class CheckRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    mode: Literal["live", "demo", "offline"] | None = None
    use_llm: bool = False


def create_app(
    default_mode: str = "live",
    cache: Cache | None = None,
    fetcher_factory=None,
) -> FastAPI:
    """Build the app. ``fetcher_factory(mode)`` lets tests inject a mocked fetcher."""
    app = FastAPI(title="Phantom Cite", version=__version__, docs_url="/api/docs", redoc_url=None)
    state: dict = {"cache": cache}

    def get_cache() -> Cache:
        if state["cache"] is None:
            state["cache"] = Cache()
        return state["cache"]

    def new_fetcher(mode: str) -> Fetcher:
        if fetcher_factory is not None:
            return fetcher_factory(mode)
        return Fetcher(mode=mode, cache=None if mode == "demo" else get_cache())

    @app.get("/api/config")
    def config() -> dict:
        return {
            "version": __version__,
            "default_mode": default_mode,
            "llm_available": llm_available(),
            "demo_available": DEMO_FIXTURE.exists(),
            "max_references": MAX_REFERENCES,
        }

    @app.get("/api/sample")
    def sample() -> dict:
        return {"text": sample_text()}

    @app.post("/api/extract-file")
    async def extract_file(file: Annotated[UploadFile, File()]) -> dict:
        suffix = Path(file.filename or "").suffix.lower()
        if suffix and suffix not in SUPPORTED_SUFFIXES:
            raise HTTPException(415, "Upload a PDF, DOCX or plain-text file.")
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "File is larger than 15 MB.")
        try:
            text = read_document(file.filename or "upload", data)
        except ExtractionError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"filename": file.filename, "text": text[:MAX_TEXT_CHARS], "chars": len(text)}

    @app.post("/api/parse")
    def parse(body: CheckRequest) -> dict:
        refs, meta = parse_text(body.text, use_llm=body.use_llm)
        return {"references": [r.model_dump() for r in refs], "meta": meta}

    @app.post("/api/check")
    async def check(body: CheckRequest) -> StreamingResponse:
        mode = body.mode or default_mode
        refs, meta = await asyncio.to_thread(parse_text, body.text, body.use_llm)
        if not refs:
            raise HTTPException(
                422,
                "No references found. Paste a reference list, or include a "
                '"References" heading above the bibliography.',
            )
        refs = refs[:MAX_REFERENCES]

        async def events() -> AsyncIterator[bytes]:
            yield _line(
                {
                    "type": "start",
                    "mode": mode,
                    "meta": meta,
                    "references": [r.model_dump() for r in refs],
                }
            )
            results = []
            fetcher = new_fetcher(mode)
            try:
                async for result in stream_check(refs, fetcher):
                    results.append(result)
                    yield _line({"type": "result", "result": result.model_dump(mode="json")})
            finally:
                await fetcher.aclose()
            results.sort(key=lambda r: r.index)
            yield _line({"type": "done", "summary": summarize(results).model_dump()})

        return StreamingResponse(
            events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"}
        )

    @app.post("/api/export/{fmt}")
    def export(fmt: Literal["apa", "csv", "json"], report: Report) -> Response:
        report.results.sort(key=lambda r: r.index)
        report.summary = summarize(report.results)
        if fmt == "apa":
            return PlainTextResponse(
                corrected_bibliography(report),
                headers={"Content-Disposition": 'attachment; filename="corrected-references.txt"'},
            )
        if fmt == "csv":
            return Response(
                report_csv(report),
                media_type="text/csv",
                headers={"Content-Disposition": 'attachment; filename="phantom-cite-report.csv"'},
            )
        return Response(
            report_json(report),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="phantom-cite-report.json"'},
        )

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def _line(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
