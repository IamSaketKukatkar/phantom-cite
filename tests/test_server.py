import io
import json

import docx
import pytest
from fastapi.testclient import TestClient

from phantomcite.cache import Cache
from phantomcite.server import create_app
from phantomcite.sources import Fetcher


@pytest.fixture
def client(router):
    return TestClient(create_app(cache=Cache(":memory:")))


def events(response):
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_index_and_static(client):
    page = client.get("/")
    assert page.status_code == 200 and "Phantom Cite" in page.text
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_config_and_sample(client):
    config = client.get("/api/config").json()
    assert config["default_mode"] == "live"
    assert config["llm_available"] is False
    assert config["demo_available"] is True
    assert "References" in client.get("/api/sample").json()["text"]


def test_check_streams_ndjson_in_demo_mode(client):
    text = client.get("/api/sample").json()["text"]
    response = client.post("/api/check", json={"text": text, "mode": "demo"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    evts = events(response)
    assert evts[0]["type"] == "start" and len(evts[0]["references"]) == 14
    results = [e["result"] for e in evts if e["type"] == "result"]
    assert len(results) == 14
    assert evts[-1]["type"] == "done"
    assert evts[-1]["summary"]["integrity_score"] == 68


def test_check_uses_live_lookups_through_injected_fetcher(scholar):
    app = create_app(fetcher_factory=lambda mode: Fetcher(mode="live", cache=Cache(":memory:")))
    client = TestClient(app)
    response = client.post(
        "/api/check",
        json={
            "text": "Hochreiter, S., & Bengio, Y. (1997). Long short-term memory. "
            "Neural Computation."
        },
    )
    result = events(response)[1]["result"]
    assert result["status"] == "mismatched"
    assert scholar.calls  # went through the (mocked) network


def test_check_rejects_text_without_references(client):
    response = client.post("/api/check", json={"text": "Just a sentence with no citations."})
    assert response.status_code == 422
    assert "No references found" in response.json()["detail"]


def test_check_validates_payload(client):
    assert client.post("/api/check", json={"text": ""}).status_code == 422
    assert client.post("/api/check", json={"text": "x", "mode": "bogus"}).status_code == 422


def test_export_roundtrip(client):
    text = client.get("/api/sample").json()["text"]
    evts = events(client.post("/api/check", json={"text": text, "mode": "demo"}))
    results = [e["result"] for e in evts if e["type"] == "result"]
    report = {"mode": "demo", "summary": {"total": 14}, "results": results}

    apa = client.post("/api/export/apa", json=report)
    assert apa.status_code == 200
    assert "attachment" in apa.headers["content-disposition"]
    assert "Hochreiter, S., & Schmidhuber, J. (1997)." in apa.text
    assert "Removed: no matching publication found" in apa.text

    csv_text = client.post("/api/export/csv", json=report).text
    assert csv_text.splitlines()[0].startswith("index,status,confidence")
    assert len(csv_text.strip().splitlines()) == 15

    data = client.post("/api/export/json", json=report).json()
    assert data["summary"]["not_found"] == 2
    assert client.post("/api/export/pdf", json=report).status_code == 422


def test_extract_file_txt_and_docx(client):
    txt = client.post("/api/extract-file", files={"file": ("refs.txt", b"Doe, J. (2020). T. V.")})
    assert txt.json()["text"].startswith("Doe")

    document = docx.Document()
    document.add_paragraph("Smith, A. (2019). From a Word file. Venue.")
    buffer = io.BytesIO()
    document.save(buffer)
    response = client.post("/api/extract-file", files={"file": ("essay.docx", buffer.getvalue())})
    assert "From a Word file" in response.json()["text"]


def test_extract_file_rejects_unsupported_type(client):
    response = client.post("/api/extract-file", files={"file": ("image.png", b"\x89PNG")})
    assert response.status_code == 415
