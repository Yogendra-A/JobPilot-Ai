import asyncio
import json

import httpx
import pytest
from mcp.types import CallToolResult, Tool
from pydantic import ValidationError

from backend.app.config import Settings
from backend.app.mcp.freehire_client import (
    FreehireAuthenticationError, FreehireClient, FreehireError, FreehireRateLimitError,
    FreehireUnavailableError,
)
from backend.app.mcp.freehire_oauth import ENDPOINT, ORIGIN
from backend.app.mcp.freehire_search import SearchFilters, SearchSession, search_with_fallback

pytestmark = pytest.mark.asyncio

ARGUMENTS = {
    "get_profile": {},
    "search_jobs": {
        "query": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"},
        "posted_within_days": {"type": "integer", "maximum": 30}, "cities": {"type": "array"},
        "countries": {"type": "array"}, "seniority": {"type": "array"},
        "employment_type": {"type": "array"}, "work_mode": {"enum": ["remote"]},
    },
    "get_job": {"slug": {"type": "string"}},
    "check_jobs_open": {"slugs": {"type": "array"}},
}


def advertised_tools() -> list[Tool]:
    return [
        Tool(name=name, inputSchema={"type": "object", "properties": arguments})
        for name, arguments in ARGUMENTS.items()
    ]


class Catalog:
    def __init__(self) -> None:
        self.calls = []
        self.discoveries = 0
        self.timeout = 0.05
        self.max_retries = 0

    async def list_tools(self):
        self.discoveries += 1
        return advertised_tools()

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "search_jobs":
            offset = arguments["offset"]
            payload = {"jobs": [{"slug": str(offset)}], "total": 2, "offset": offset}
        elif name == "get_job":
            await asyncio.sleep(0.001)
            payload = {"description": "Full job text"}
        elif name == "check_jobs_open":
            payload = {"jobs": [{"slug": "0", "status": "open"}]}
        else:
            payload = {"profile": {}}
        return CallToolResult(content=[], structuredContent=payload)


async def test_runtime_discovery_filters_and_pagination():
    catalog = Catalog()
    session = SearchSession(catalog)
    assert Settings(freehire_search_days="14").freehire_search_days == 14
    with pytest.raises(ValidationError):
        SearchFilters(query="python", posted_within_days=1)
    with pytest.raises(FreehireError, match="local validation of work_mode"):
        await session.search(SearchFilters(query="python", work_mode="hybrid"))
    assert catalog.calls == []
    filters = SearchFilters(
        query="python", countries=["IN"], cities=["Bengaluru", "Bangalore", "Chennai"],
        work_mode="remote", seniority=["intern", "junior"],
        employment_type=["full_time", "internship"], limit=1,
    )
    results = await session.search(filters, max_pages=2)
    assert [job.slug for job in results.jobs] == ["0", "1"]
    assert results.pages == 2
    assert catalog.discoveries == 1
    assert [args["offset"] for _, args in catalog.calls] == [0, 1]
    assert catalog.calls[0][1]["posted_within_days"] == 3
    assert (await session.check_jobs_open(["0", "0"]))["jobs"][0]["status"] == "open"


async def test_detail_cache_deduplicates_inside_and_across_batches():
    catalog = Catalog()
    session = SearchSession(catalog, detail_concurrency=1)
    first, second = await asyncio.gather(session.details(["a", "a", "b"]), session.details(["a"]))
    assert [item.slug for item in first] == ["a", "b"]
    assert first[0] is second[0] is await session.get_job("a")
    assert first[0].description == "Full job text"
    assert catalog.calls == [("get_job", {"slug": "a"}), ("get_job", {"slug": "b"})]


async def test_explicit_fallback_keeps_provenance_and_failure(monkeypatch):
    session = SearchSession(FreehireClient(ENDPOINT))
    filters = SearchFilters(query="Python", countries=["IN"])
    with pytest.raises(FreehireAuthenticationError, match="No standalone"):
        await search_with_fallback(session, filters)

    def handler(request):
        assert request.url.path == "/api/v1/jobs/search"
        assert "authorization" not in request.headers
        assert request.url.params["posted_within_days"] == "3"
        return httpx.Response(200, json={"data": [{"public_slug": "rest-job"}], "meta": {"total": 1}})

    original = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=transport, **kwargs))
    results = await search_with_fallback(session, filters, allow_rest=True)
    assert results.source == results.jobs[0].source == "freehire_rest"
    assert "FreehireAuthenticationError" in results.mcp_failure


async def test_sdk_initializes_and_discovers_with_bearer(monkeypatch):
    methods = []

    def handler(request):
        assert request.headers["authorization"] == "Bearer mock-key"
        message = json.loads(request.content)
        method = message["method"]
        methods.append(method)
        if method == "initialize":
            result = {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "fixture", "version": "1"}}
        elif method == "notifications/initialized":
            return httpx.Response(202)
        else:
            assert method == "tools/list"
            if not message.get("params", {}).get("cursor"):
                result = {"tools": [tool.model_dump(exclude_none=True) for tool in advertised_tools()[:2]],
                          "nextCursor": "next"}
            else:
                result = {"tools": [tool.model_dump(exclude_none=True) for tool in advertised_tools()[2:]]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})

    original = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=transport, **kwargs))
    search = SearchSession(FreehireClient(ENDPOINT, "mock-key", max_retries=0))
    await search.discover()
    assert set(search.schemas) == ARGUMENTS.keys()
    assert methods == ["initialize", "notifications/initialized", "tools/list", "tools/list"]


@pytest.mark.parametrize(
    ("status", "error", "expected"),
    [(401, FreehireAuthenticationError, "HTTP 401"), (429, FreehireRateLimitError, "HTTP 429")],
)
async def test_sdk_http_failure_classification(monkeypatch, status, error, expected):
    original = httpx.AsyncClient

    def transport(request):
        return httpx.Response(status, headers={"Retry-After": "45"})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(transport), **kwargs))
    with pytest.raises(error, match=expected):
        await FreehireClient(ENDPOINT, "mock-key", timeout=1, max_retries=2).list_tools()


async def test_sdk_timeout_is_unavailable(monkeypatch):
    original = httpx.AsyncClient

    async def slow(request):
        await asyncio.sleep(1)
        return httpx.Response(200)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(slow), **kwargs))
    with pytest.raises(FreehireUnavailableError, match="timed out"):
        await FreehireClient(ENDPOINT, "mock-key", timeout=0.02, max_retries=0).list_tools()

