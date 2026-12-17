"""Shared fixtures. All HTTP is intercepted by respx: tests never touch the network."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import unquote

import httpx
import pytest
import respx

from phantomcite.cache import Cache
from phantomcite.sources import Fetcher


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """No real network, no writes to the user's cache, no API key leakage."""
    monkeypatch.setenv("PHANTOMCITE_CACHE", str(tmp_path / "cache.sqlite3"))
    for var in ("PHANTOMCITE_LLM_BASE_URL", "PHANTOMCITE_LLM_MODEL", "PHANTOMCITE_LLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    # Rate limiting is tested separately; keep the suite fast.
    monkeypatch.setattr("phantomcite.sources.http.HOST_INTERVALS", {})
    monkeypatch.setattr("phantomcite.sources.http.DEFAULT_INTERVAL", 0.0)
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture
def router(_isolate):
    return _isolate


@dataclass
class FakeWork:
    doi: str
    title: str
    authors: list[tuple[str, str]]
    year: int
    venue: str


@dataclass
class FakeScholar:
    """A miniature Crossref + OpenAlex + doi.org backed by an in-memory list."""

    works: list[FakeWork] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)

    def _rank(self, query: str) -> list[FakeWork]:
        words = set(re.findall(r"\w+", query.lower()))

        def overlap(w: FakeWork) -> int:
            return len(words & set(re.findall(r"\w+", w.title.lower())))

        return [w for w in sorted(self.works, key=overlap, reverse=True) if overlap(w) > 0][:5]

    def _find(self, doi: str) -> FakeWork | None:
        return next((w for w in self.works if w.doi.lower() == doi.lower()), None)

    @staticmethod
    def crossref_item(w: FakeWork) -> dict:
        return {
            "DOI": w.doi,
            "title": [w.title],
            "author": [{"given": g, "family": f} for g, f in w.authors],
            "issued": {"date-parts": [[w.year]]},
            "container-title": [w.venue],
            "type": "journal-article",
            "URL": f"https://doi.org/{w.doi}",
            "is-referenced-by-count": 10,
        }

    @staticmethod
    def openalex_item(w: FakeWork) -> dict:
        return {
            "id": f"https://openalex.org/W{abs(hash(w.doi)) % 10**8}",
            "doi": f"https://doi.org/{w.doi}",
            "display_name": w.title,
            "publication_year": w.year,
            "authorships": [{"author": {"display_name": f"{g} {f}"}} for g, f in w.authors],
            "primary_location": {"source": {"display_name": w.venue}},
            "type": "article",
            "cited_by_count": 10,
        }

    def install(self, router: respx.Router) -> None:
        def handle(request: httpx.Request) -> httpx.Response:
            self.calls.append(str(request.url))
            path = unquote(request.url.path)
            host = request.url.host
            if host == "doi.org":
                doi = path.removeprefix("/api/handles/")
                if self._find(doi):
                    return httpx.Response(200, json={"responseCode": 1, "handle": doi})
                return httpx.Response(404, json={"responseCode": 100, "handle": doi})
            if host == "api.crossref.org":
                if path == "/works":
                    query = request.url.params.get("query.bibliographic", "")
                    items = [self.crossref_item(w) for w in self._rank(query)]
                    return httpx.Response(200, json={"message": {"items": items}})
                work = self._find(path.removeprefix("/works/"))
                if work:
                    return httpx.Response(200, json={"message": self.crossref_item(work)})
                return httpx.Response(404, text="Resource not found.")
            if host == "api.openalex.org":
                if path == "/works":
                    query = request.url.params.get("search", "")
                    return httpx.Response(
                        200, json={"results": [self.openalex_item(w) for w in self._rank(query)]}
                    )
                work = self._find(path.removeprefix("/works/doi:"))
                if work:
                    return httpx.Response(200, json=self.openalex_item(work))
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(500)

        router.route(host__in=["doi.org", "api.crossref.org", "api.openalex.org"]).mock(
            side_effect=handle
        )


ATTENTION = FakeWork(
    "10.48550/arxiv.1706.03762",
    "Attention Is All You Need",
    [("Ashish", "Vaswani"), ("Noam", "Shazeer"), ("Niki", "Parmar")],
    2017,
    "Advances in Neural Information Processing Systems",
)
LSTM = FakeWork(
    "10.1162/neco.1997.9.8.1735",
    "Long Short-Term Memory",
    [("Sepp", "Hochreiter"), ("Jürgen", "Schmidhuber")],
    1997,
    "Neural Computation",
)
DEEP_LEARNING = FakeWork(
    "10.1038/nature14539",
    "Deep learning",
    [("Yann", "LeCun"), ("Yoshua", "Bengio"), ("Geoffrey", "Hinton")],
    2015,
    "Nature",
)
DL_BOOK = FakeWork(
    "10.5555/dlbook",
    "Deep Learning",
    [("Ian", "Goodfellow"), ("Yoshua", "Bengio"), ("Aaron", "Courville")],
    2016,
    "MIT Press",
)
RESNET = FakeWork(
    "10.1109/cvpr.2016.90",
    "Deep Residual Learning for Image Recognition",
    [("Kaiming", "He"), ("Xiangyu", "Zhang"), ("Shaoqing", "Ren"), ("Jian", "Sun")],
    2016,
    "2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR)",
)


@pytest.fixture
def scholar(router) -> FakeScholar:
    fake = FakeScholar(works=[ATTENTION, LSTM, DEEP_LEARNING, DL_BOOK, RESNET])
    fake.install(router)
    return fake


@pytest.fixture
async def live_fetcher():
    fetcher = Fetcher(mode="live", cache=Cache(":memory:"), retries=0)
    yield fetcher
    await fetcher.aclose()


def write_fixture(path, entries: dict) -> None:
    path.write_text(json.dumps(entries), encoding="utf-8")
