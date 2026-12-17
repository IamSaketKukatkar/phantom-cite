import json

import httpx

from phantomcite.llm import llm_available, refine_with_llm
from phantomcite.parser import parse_reference

BASE = "http://llm.test/v1"
MESSY = parse_reference("see: smith j & lee k - quantum gradient folding - icml 2019", 1)
CLEAN = parse_reference("Doe, J. (2020). A clean title. Venue.", 2)


def configure(monkeypatch, key="secret"):
    monkeypatch.setenv("PHANTOMCITE_LLM_BASE_URL", BASE)
    monkeypatch.setenv("PHANTOMCITE_LLM_MODEL", "parser-model")
    if key:
        monkeypatch.setenv("PHANTOMCITE_LLM_API_KEY", key)


def completion(payload) -> httpx.Response:
    content = json.dumps(payload) if not isinstance(payload, str) else payload
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


PARSED = {
    "references": [
        {
            "id": 1,
            "title": "Quantum gradient folding",
            "authors": [{"given": "J.", "family": "Smith"}, {"given": "K.", "family": "Lee"}],
            "year": 2019,
            "venue": "ICML",
            "doi": "",
        }
    ]
}


def test_llm_unavailable_without_configuration(router):
    assert llm_available() is False
    assert refine_with_llm([MESSY]) == [MESSY]
    assert router.calls.call_count == 0


def test_refines_only_low_confidence_entries(monkeypatch, router):
    configure(monkeypatch)
    route = router.post(f"{BASE}/chat/completions").mock(return_value=completion(PARSED))
    refined = refine_with_llm([MESSY, CLEAN])
    assert refined[0].parsed_by == "llm"
    assert refined[0].title == "Quantum gradient folding"
    assert [a.family for a in refined[0].authors] == ["Smith", "Lee"]
    assert refined[0].year == 2019
    assert refined[1] == CLEAN

    request = route.calls.last.request
    body = json.loads(request.content)
    assert request.headers["authorization"] == "Bearer secret"
    assert body["model"] == "parser-model"
    assert 'entry id="1"' in body["messages"][1]["content"]
    assert "Doe, J." not in body["messages"][1]["content"]


def test_api_key_is_optional_for_local_servers(monkeypatch, router):
    configure(monkeypatch, key="")
    route = router.post(f"{BASE}/chat/completions").mock(return_value=completion(PARSED))
    refine_with_llm([MESSY])
    assert "authorization" not in route.calls.last.request.headers


def test_fenced_json_is_accepted(monkeypatch, router):
    configure(monkeypatch)
    fenced = "```json\n" + json.dumps(PARSED) + "\n```"
    router.post(f"{BASE}/chat/completions").mock(return_value=completion(fenced))
    assert refine_with_llm([MESSY])[0].title == "Quantum gradient folding"


def test_http_errors_fall_back_to_rule_based_parse(monkeypatch, router):
    configure(monkeypatch)
    router.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(500))
    assert refine_with_llm([MESSY]) == [MESSY]


def test_garbage_output_falls_back(monkeypatch, router):
    configure(monkeypatch)
    router.post(f"{BASE}/chat/completions").mock(return_value=completion("not json at all"))
    assert refine_with_llm([MESSY]) == [MESSY]
