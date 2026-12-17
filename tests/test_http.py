import json

import httpx
import pytest

from phantomcite.cache import Cache
from phantomcite.sources import Fetcher, SourceUnavailable
from phantomcite.sources.http import USER_AGENT, cache_key

URL = "https://api.crossref.org/works"


async def test_live_mode_caches_responses(router):
    route = router.get(URL).mock(return_value=httpx.Response(200, json={"ok": 1}))
    cache = Cache(":memory:")
    async with Fetcher(mode="live", cache=cache) as fetcher:
        first = await fetcher.get_json(URL, {"q": "x"})
        second = await fetcher.get_json(URL, {"q": "x"})
    assert first.data == second.data == {"ok": 1}
    assert route.call_count == 1
    assert len(cache) == 1


async def test_generic_user_agent_without_personal_details(router):
    route = router.get(URL).mock(return_value=httpx.Response(200, json={}))
    async with Fetcher(mode="live", cache=None) as fetcher:
        await fetcher.get_json(URL)
    ua = route.calls.last.request.headers["user-agent"]
    assert ua == USER_AGENT == "phantom-cite/1.0"
    assert "@" not in route.calls.last.request.url.query.decode()


async def test_404_is_an_answer_and_is_cached(router):
    route = router.get(URL).mock(return_value=httpx.Response(404, text="nope"))
    cache = Cache(":memory:")
    async with Fetcher(mode="live", cache=cache) as fetcher:
        assert (await fetcher.get_json(URL)).status == 404
        assert (await fetcher.get_json(URL)).status == 404
    assert route.call_count == 1


async def test_retries_server_errors_then_succeeds(router, monkeypatch):
    monkeypatch.setattr("phantomcite.sources.http.asyncio.sleep", _no_sleep)
    route = router.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(429), httpx.Response(200, json={"a": 1})]
    )
    async with Fetcher(mode="live", cache=None, retries=2) as fetcher:
        result = await fetcher.get_json(URL)
    assert result.data == {"a": 1}
    assert route.call_count == 3


async def test_gives_up_after_retries(router, monkeypatch):
    monkeypatch.setattr("phantomcite.sources.http.asyncio.sleep", _no_sleep)
    router.get(URL).mock(side_effect=httpx.ConnectError("down"))
    async with Fetcher(mode="live", cache=None, retries=1) as fetcher:
        with pytest.raises(SourceUnavailable):
            await fetcher.get_json(URL)


async def test_offline_mode_never_hits_network(router):
    route = router.get(URL).mock(return_value=httpx.Response(200, json={}))
    cache = Cache(":memory:")
    cache.set(cache_key(URL, {"q": "cached"}), {"status": 200, "data": {"hit": True}})
    async with Fetcher(mode="offline", cache=cache) as fetcher:
        assert (await fetcher.get_json(URL, {"q": "cached"})).data == {"hit": True}
        with pytest.raises(SourceUnavailable):
            await fetcher.get_json(URL, {"q": "other"})
    assert route.call_count == 0


async def test_demo_mode_reads_fixture(tmp_path):
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps({cache_key(URL, {"q": "a"}): {"status": 200, "data": [1]}}))
    async with Fetcher(mode="demo", fixture_path=path) as fetcher:
        assert (await fetcher.get_json(URL, {"q": "a"})).data == [1]
        with pytest.raises(SourceUnavailable):
            await fetcher.get_json(URL, {"q": "missing"})


def test_cache_key_is_order_independent():
    assert cache_key(URL, {"b": 2, "a": 1}) == cache_key(URL, {"a": 1, "b": 2})


def test_cache_expiry(tmp_path):
    cache = Cache(tmp_path / "c.sqlite3", ttl=-1)
    cache.set("k", {"v": 1})
    assert cache.get("k") is None


async def test_throttle_spaces_requests(monkeypatch):
    from phantomcite.sources import http

    monkeypatch.setattr(http, "HOST_INTERVALS", {"example.org": 0.05})
    throttle = http._HostThrottle()
    import time

    start = time.monotonic()
    for _ in range(3):
        await throttle.wait("example.org")
    assert time.monotonic() - start >= 0.09


async def _no_sleep(*_args, **_kwargs):
    return None


async def test_secret_params_are_sent_but_never_cached(router):
    route = router.get(URL).mock(return_value=httpx.Response(200, json={"ok": 1}))
    cache = Cache(":memory:")
    async with Fetcher(mode="live", cache=cache) as fetcher:
        await fetcher.get_json(URL, {"q": "x"}, secret_params={"api_key": "k123"})
        assert "k123" not in json.dumps(fetcher.recorded)
    assert "api_key=k123" in str(route.calls.last.request.url)
    assert cache.get(cache_key(URL, {"q": "x"})) is not None
