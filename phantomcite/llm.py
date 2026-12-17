"""Optional LLM-assisted parsing for entries the rule-based parser struggles with.

Works with any OpenAI-compatible ``/chat/completions`` endpoint (hosted APIs, or a
local server such as Ollama, llama.cpp or vLLM). It is enabled only when both
``PHANTOMCITE_LLM_BASE_URL`` and ``PHANTOMCITE_LLM_MODEL`` are set;
``PHANTOMCITE_LLM_API_KEY`` is sent as a bearer token when present.

The model is used strictly as a *parser* (raw string -> fields). Every verdict still
comes from Crossref, OpenAlex and doi.org, so a model hallucination can never mark a
fabricated reference as verified.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import httpx

from .models import ParsedReference, Person
from .textutil import clean_doi

log = logging.getLogger(__name__)

LOW_CONFIDENCE = 0.75
TIMEOUT = 60.0

SYSTEM_PROMPT = (
    "You extract bibliographic fields from reference-list entries. Copy values exactly "
    "as written in the entry; do not correct, complete or look up anything. Use an empty "
    "string or 0 when a field is absent. Authors are listed in the order written, each "
    "split into given names (or initials) and family name.\n"
    "Reply with JSON only, shaped as: "
    '{"references": [{"id": <int>, "title": "", "authors": [{"given": "", "family": ""}], '
    '"year": 0, "venue": "", "doi": ""}]}'
)


def llm_settings() -> dict[str, str] | None:
    base_url = os.environ.get("PHANTOMCITE_LLM_BASE_URL", "").strip()
    model = os.environ.get("PHANTOMCITE_LLM_MODEL", "").strip()
    if not base_url or not model:
        return None
    return {
        "base_url": base_url.rstrip("/"),
        "model": model,
        "api_key": os.environ.get("PHANTOMCITE_LLM_API_KEY", "").strip(),
    }


def llm_available() -> bool:
    return llm_settings() is not None


def _apply(ref: ParsedReference, item: dict[str, Any]) -> ParsedReference:
    updated = ref.model_copy(deep=True)
    if isinstance(item.get("title"), str) and item["title"].strip():
        updated.title = item["title"].strip()
    authors = [
        Person(given=str(a.get("given", "")).strip(), family=str(a["family"]).strip())
        for a in item.get("authors") or []
        if isinstance(a, dict) and str(a.get("family", "")).strip()
    ]
    if authors:
        updated.authors = authors
    try:
        year = int(item.get("year") or 0)
    except (TypeError, ValueError):
        year = 0
    if 1500 < year < 2100:
        updated.year = year
    if isinstance(item.get("venue"), str) and item["venue"].strip():
        updated.venue = item["venue"].strip()
    if isinstance(item.get("doi"), str) and item["doi"].strip() and not updated.doi:
        updated.doi = clean_doi(item["doi"])
    updated.parsed_by = "llm"
    updated.parse_confidence = round(
        0.5 * bool(updated.title) + 0.25 * bool(updated.authors) + 0.25 * bool(updated.year), 2
    )
    return updated


def _extract_json(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{") :]
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start : end + 1])


def refine_with_llm(
    refs: list[ParsedReference],
    client: httpx.Client | None = None,
    threshold: float = LOW_CONFIDENCE,
) -> list[ParsedReference]:
    """Re-parse low-confidence entries with the configured LLM. Never raises."""
    targets = [r for r in refs if r.parse_confidence < threshold]
    settings = llm_settings()
    if not targets or settings is None:
        return refs

    entries = "\n".join(f'<entry id="{r.index}">{r.raw}</entry>' for r in targets)
    headers = {"Content-Type": "application/json"}
    if settings["api_key"]:
        headers["Authorization"] = f"Bearer {settings['api_key']}"
    payload = {
        "model": settings["model"],
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Parse these entries:\n{entries}"},
        ],
    }
    owns_client = client is None
    http = client or httpx.Client(timeout=TIMEOUT)
    try:
        response = http.post(
            f"{settings['base_url']}/chat/completions", json=payload, headers=headers
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        items = {int(i["id"]): i for i in _extract_json(content)["references"]}
    except Exception as exc:  # optional feature: degrade to the rule-based parse
        log.warning("LLM-assisted parsing unavailable: %s", exc)
        return refs
    finally:
        if owns_client:
            http.close()

    return [_apply(r, items[r.index]) if r.index in items else r for r in refs]
