import asyncio
import json
import logging
import socket
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from backend.app import discovery_api
from backend.app.automation import Automation
from backend.app.candidate_api import get_candidate_store
from backend.app.discovery import Discovery, FreehireAgent, HiringAntAgent, Job, Page, Search, flag_duplicates
from backend.app.discovery_policy import DiscoveryError
from backend.app.ingestion import execute_ingestion
from backend.app.job_repository import JobRepository
from backend.app.jobs_api import get_repository
from backend.app.main import app
from backend.app.mcp import hiringant_client
from backend.app.mcp.freehire_search import Job as FreehireJob, SearchResults
from backend.tests.test_matching import store


class FixtureAgent:
    def __init__(self, provider, start=None, wait=None, error=None):
        self.provider = provider
        self.start, self.wait, self.error = start, wait, error

    async def search(self, request):
        if self.start:
            self.start.set()
        if self.wait:
            await self.wait.wait()
        if self.error:
            raise RuntimeError(self.error)
        return Page([Job(self.provider, "same-id", "Fixture Engineer", "Example", "Chennai", None, None)], 1, False)

    async def details(self, job_id):
        return {"title": "Fixture Engineer", "description": "TransientSentinel. Python required. Minimum CGPA 8.5/10."}


def orchestrator(freehire, hiringant, timeout=0.2):
    return Discovery({"freehire": freehire, "hiringant": hiringant}, {"freehire": timeout, "hiringant": 0.5})


@pytest.mark.asyncio
async def test_manual_execution_concurrency_and_transient_duplicates():
    left, right = asyncio.Event(), asyncio.Event()
    service = orchestrator(FixtureAgent("freehire", left, right), FixtureAgent("hiringant", right, left))
    result = await service.search(Search(provider="both", query="Engineer"))
    freehire, hiringant = result["agents"]
    assert left.is_set() and right.is_set()
    assert [agent["status"] for agent in result["agents"]] == ["succeeded", "succeeded"]
    assert freehire["jobs"][0].possible_duplicates == ["hiringant:same-id"]
    assert hiringant["jobs"][0].possible_duplicates == ["freehire:same-id"]
    assert all(agent["count"] == 1 for agent in result["agents"])
    for provider in ("freehire", "hiringant"):
        single = await service.search(Search(provider=provider, query="Engineer"))
        assert [run["provider"] for run in single["agents"]] == [provider]
        assert not single["agents"][0]["jobs"][0].possible_duplicates


@pytest.mark.asyncio
@pytest.mark.parametrize("timeout", [False, True])
async def test_agent_failure_and_timeout_leave_other_result_intact(timeout):
    failed = FixtureAgent("freehire", wait=asyncio.Event() if timeout else None, error="private upstream body")
    service = orchestrator(failed, FixtureAgent("hiringant"), timeout=0.01)
    result = await service.search(Search(provider="both", query="Engineer"))
    first, second = result["agents"]
    assert first["error"]["code"] == ("timeout" if timeout else "discovery_failed")
    assert second["count"] == 1 and not service.active
    assert "private upstream body" not in repr(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("malformed", [{"jobs": []}, Page([], True, False), Page(None, 0, False),
                                       Page([{"provider": "hiringant"}], 1, False),
                                       Page([Job("hiringant", "bad", "\ud800", None, None, None, None)], 1, False)])
async def test_invalid_adapter_result_is_isolated(malformed):
    class Invalid:
        async def search(self, request):
            return malformed

    service = orchestrator(FixtureAgent("freehire"), Invalid())
    result = await service.search(Search(provider="both", query="Engineer"))
    good, bad = result["agents"]
    assert good["count"] == 1 and good["status"] == "succeeded"
    assert bad["error"] == {"code": "invalid_provider_response", "retry_after": None}
    assert result["duration_seconds"] >= max(good["duration_seconds"], bad["duration_seconds"])
    assert not service.active


@pytest.mark.asyncio
async def test_both_provider_errors_are_returned_independently():
    service = orchestrator(FixtureAgent("freehire", error="private Freehire"),
                           FixtureAgent("hiringant", error="private HiringAnt"))
    result = await service.search(Search(provider="both", query="Engineer"))
    assert [(run["provider"], run["error"]["code"]) for run in result["agents"]] == [
        ("freehire", "discovery_failed"), ("hiringant", "discovery_failed"),
    ]
    assert "private" not in repr(result) and not service.active


def test_same_provider_id_alone_is_not_cross_provider_duplicate_evidence():
    left = Job("freehire", "same-id", "Engineer", "Example", None, None, None)
    right = Job("hiringant", "same-id", "Engineer", "Other company", None, None, None)
    flag_duplicates([left], [right])
    assert left.identity != right.identity and not left.possible_duplicates and not right.possible_duplicates


@pytest.mark.asyncio
async def test_concurrent_requests_cannot_overlap_the_same_agent():
    started, release = asyncio.Event(), asyncio.Event()
    service = orchestrator(FixtureAgent("freehire", started, release), FixtureAgent("hiringant"))
    request = Search(provider="freehire", query="Engineer")
    first = asyncio.create_task(service.search(request))
    await started.wait()
    overlap = await service.search(request)
    assert overlap["agents"][0]["error"]["code"] == "provider_busy"
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert not service.active


@pytest.mark.asyncio
async def test_freehire_agent_reuses_existing_session(monkeypatch):
    calls = []

    class Existing:
        async def get_profile(self):
            calls.append("profile")

        async def search(self, filters):
            calls.append(filters)
            return SearchResults([FreehireJob("free-id", "freehire_mcp", {"title": "Engineer"})], 1, 1, False, "freehire_mcp")

    monkeypatch.setattr(FreehireAgent, "session", staticmethod(Existing))
    result = await FreehireAgent().search(Search(provider="freehire", query="Engineer", city="Chennai"))
    assert calls[0] == "profile" and calls[1].cities == ["Chennai"]
    assert result.jobs[0].identity == "freehire:free-id"


@pytest.mark.asyncio
@pytest.mark.parametrize("rows,count", [
    ([{"job_id": "h-id", "apply_url": "https://example.invalid/jobs/one?next=https://example.invalid"}], 1),
    ([], 0),
    ([{"job_id": "h-id", "apply_url": "https://PrivateFixtureSseText invalid/apply"}], None),
])
async def test_hiringant_sdk_uses_public_transport_and_suppresses_payload_logs(monkeypatch, caplog, rows, count):
    requests = []
    original = httpx.AsyncClient

    def transport(request):
        assert str(request.url) == hiringant_client.ENDPOINT
        assert "authorization" not in request.headers and "cookie" not in request.headers
        rpc = json.loads(request.content)
        requests.append(rpc)
        if rpc["method"] == "initialize":
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "Fixture", "version": "1"}}
        elif rpc["method"] == "notifications/initialized":
            return httpx.Response(202)
        elif rpc["method"] == "tools/list":
            result = {"tools": [{"name": "search_jobs", "inputSchema": {"type": "object", "properties": {
                "query": {"type": "string"}, "page": {"type": "integer"}, "posted_within_days": {"type": "integer"},
            }}}]}
        else:
            result = {"content": [{"type": "text", "text": "PrivateFixtureSseText"}],
                      "structuredContent": {"jobs": rows, "total": len(rows), "page": 1, "has_more": False}}
            body = json.dumps({"jsonrpc": "2.0", "id": rpc["id"], "result": result})
            return httpx.Response(200, text=f"event: message\ndata: {body}\n\n",
                                  headers={"Content-Type": "text/event-stream"})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rpc["id"], "result": result})

    monkeypatch.setattr(hiringant_client.httpx, "AsyncClient",
                        lambda **kw: original(transport=httpx.MockTransport(transport), **kw))
    caplog.set_level(logging.DEBUG)
    client = hiringant_client.HiringAntClient()
    with pytest.raises(DiscoveryError, match="provider_policy_denied"):
        await client.call("submit_application", {})
    result = await orchestrator(FixtureAgent("freehire"), HiringAntAgent(client)).search(
        Search(provider="both", query="Engineer"))
    arguments = next(rpc["params"]["arguments"] for rpc in requests if rpc["method"] == "tools/call")
    assert arguments == {"query": "Engineer", "page": 1, "posted_within_days": 30}
    freehire, hiringant = result["agents"]
    assert freehire["status"] == "succeeded" and freehire["count"] == 1
    if count is None:
        assert hiringant["status"] == "failed" and hiringant["count"] == 0
        assert hiringant["error"] == {"code": "invalid_provider_response", "retry_after": None}
    else:
        assert hiringant["status"] == "succeeded" and hiringant["count"] == count
        assert hiringant["error"] is None
        if count:
            job = hiringant["jobs"][0]
            assert job.title is None and job.vacancy_status == "unknown"
            assert job.application_url == rows[0]["apply_url"]
    assert "PrivateFixtureSseText" not in caplog.text + repr(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("payload,valid", [
    ({"jobs": [], "total": 0, "page": 1, "has_more": False}, True),
    ({"jobs": []}, True),
    ({}, False),
    ({"jobs": {}}, False),
    ({"jobs": [None, {"job_id": 42}], "total": -1, "has_more": "invalid"}, False),
    ({"jobs": [{"job_id": "good"}, {"title": "private-fixture"}]}, False),
    ({"jobs": [{"job_id": "good", "title": []}]}, False),
    ({"jobs": [{"job_id": "good", "apply_url": "/private-fixture"}]}, False),
    ({"jobs": [{"job_id": "good"}] * 20 + [None]}, False),
    ({"jobs": [], "total": True}, False),
    ({"jobs": [], "has_more": None}, False),
    ({"jobs": [], "page": 2}, False),
])
async def test_hiringant_wire_payload_keeps_empty_results_distinct_from_errors(payload, valid, caplog):
    class Transport:
        async def call(self, name, arguments):
            assert name == "search_jobs" and arguments["page"] == 1
            return payload

    service = orchestrator(FixtureAgent("freehire"), HiringAntAgent(Transport()))
    result = await service.search(Search(provider="both", query="Engineer"))
    freehire, hiringant = result["agents"]
    assert freehire["status"] == "succeeded" and freehire["count"] == 1
    assert hiringant["status"] == ("succeeded" if valid else "failed")
    assert hiringant["count"] == 0
    assert hiringant["error"] == (None if valid else {"code": "invalid_provider_response", "retry_after": None})
    assert "private-fixture" not in repr(result) + caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("http_date", [False, True])
async def test_hiringant_429_cooldown_and_retry_after(monkeypatch, http_date):
    calls = []
    original = httpx.AsyncClient

    def transport(request):
        calls.append(request)
        retry = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True) if http_date else "30"
        return httpx.Response(429, headers={"Retry-After": retry})

    monkeypatch.setattr(hiringant_client.httpx, "AsyncClient",
                        lambda **kw: original(transport=httpx.MockTransport(transport), **kw))
    service = orchestrator(FixtureAgent("freehire"), HiringAntAgent(hiringant_client.HiringAntClient()))
    for _ in range(2):
        result = await service.search(Search(provider="hiringant", query="Engineer"))
        error = result["agents"][0]["error"]
        assert error["code"] == "rate_limited" and 29 <= error["retry_after"] <= 30
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["single", "combined", "timeout_race"])
async def test_http_disconnect_releases_only_owned_provider_tasks(monkeypatch, mode):
    owned_started, owned_cleanup = asyncio.Event(), asyncio.Event()
    cleanup_started, cleanup_release = asyncio.Event(), asyncio.Event()
    second_started, second_release, second_cleanup = asyncio.Event(), asyncio.Event(), asyncio.Event()
    owned_calls = 0

    class Owned:
        async def search(self, request):
            nonlocal owned_calls
            owned_calls += 1
            if owned_calls == 1:
                owned_started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cleanup_started.set()
                    if mode == "timeout_race":
                        await cleanup_release.wait()
                    owned_cleanup.set()
            return Page([], 0, False)

    class Second:
        async def search(self, request):
            second_started.set()
            try:
                await second_release.wait()
                return Page([], 0, False)
            finally:
                second_cleanup.set()

    service = Discovery({"freehire": Owned(), "hiringant": Second()},
                        {"freehire": 0.12 if mode == "timeout_race" else 4, "hiringant": 4})
    monkeypatch.setattr(discovery_api, "service", service)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/api/discovery/search"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", access_log=False, log_level="error"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        client_tasks = []
        try:
            async with asyncio.timeout(3):
                while not server.started:
                    await asyncio.sleep(0.01)
                async with httpx.AsyncClient(trust_env=False) as client:
                    async def post(provider):
                        return await client.post(url, json={"provider": provider, "query": "Engineer"})

                    unrelated = asyncio.create_task(post("hiringant")) if mode != "combined" else None
                    if unrelated:
                        client_tasks.append(unrelated)
                        await second_started.wait()
                    abandoned = asyncio.create_task(post("both" if mode != "single" else "freehire"))
                    client_tasks.append(abandoned)
                    await owned_started.wait()
                    await second_started.wait()
                    if mode == "timeout_race":
                        await cleanup_started.wait()
                    abandoned.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await abandoned
                    if mode == "timeout_race":
                        busy = await post("freehire")
                        assert busy.json()["agents"][0]["error"]["code"] == "provider_busy"
                        cleanup_release.set()
                    await owned_cleanup.wait()
                    reply = await post("freehire")
                    assert reply.json()["agents"][0]["status"] == "succeeded"
                    if unrelated:
                        assert "hiringant" in service.active and not second_cleanup.is_set()
                        second_release.set()
                        assert (await unrelated).json()["agents"][0]["status"] == "succeeded"
                    else:
                        await second_cleanup.wait()
                    assert not service.active
        finally:
            cleanup_release.set()
            for task in client_tasks:
                task.cancel()
            await asyncio.gather(*client_tasks, return_exceptions=True)
            server.should_exit = True
            await serving
    assert not [task for task in asyncio.all_tasks() if task.get_name().startswith("discovery-")]


def test_transient_routes_only_read_candidate_data_and_reject_persistence(store, monkeypatch, caplog):
    service = orchestrator(FixtureAgent("freehire"), FixtureAgent("hiringant"))
    monkeypatch.setattr(discovery_api, "service", service)
    monkeypatch.setitem(app.dependency_overrides, get_candidate_store, lambda: store)
    monkeypatch.setitem(app.dependency_overrides, get_repository, lambda: JobRepository(store.engine))
    tables = inspect(store.engine).get_table_names()

    def snapshot():
        with store.engine.connect() as connection:
            return {table: connection.execute(text(f'SELECT * FROM "{table}"')).all() for table in tables}

    before = snapshot()
    files = {path: path.read_bytes() for path in store.root.parent.rglob("*") if path.is_file()}
    caplog.set_level(logging.DEBUG)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 54321)) as client:
        status = client.get("/api/discovery/agents")
        policy = next(item for item in status.json() if item["provider"] == "hiringant")
        assert policy["availability"] == "unchecked" and not policy["persistent_ingestion"]
        assert not policy["scheduled_execution"] and not policy["vacancy_verification"]
        search = client.post("/api/discovery/search", json={"provider": "hiringant", "query": "Engineer"})
        assert search.json()["agents"][0]["count"] == 1
        detail = client.post("/api/discovery/details", json={"provider": "hiringant", "job_id": "same-id"})
        assert "TransientSentinel" in detail.json()["description"]
        assert detail.json()["assessment"]["eligibility"] == "INELIGIBLE"
        assert any(row["kind"] == "cgpa_min" for row in detail.json()["assessment"]["requirements"])
        rejected = client.post("/api/discovery/search", json={"provider": "hiringant", "query": "Engineer", "persist": True})
        assert rejected.status_code == 422
        assert client.post("/api/jobs/ingest", json={"provider": "hiringant"}).status_code == 422
        assert client.post("/api/automation/run-now", json={"kind": "discovery", "provider": "hiringant"}).status_code == 422
        assert client.post("/api/automation/schedules", json={"name": "Fixture", "kind": "discovery", "times": ["12:00"],
                                                              "provider": "hiringant"}).status_code == 422
        for response in (status, search, detail, rejected):
            assert response.headers["Cache-Control"] == "no-store"
        assert client.get("/api/discovery/agents", headers={"Origin": "https://example.invalid"}).status_code == 403
    assert "TransientSentinel" not in caplog.text
    with pytest.raises(DiscoveryError, match="provider_policy_denied"):
        asyncio.run(Automation(JobRepository(store.engine)).run("discovery", "scheduled", provider="hiringant"))
    with pytest.raises(DiscoveryError, match="provider_policy_denied"):
        asyncio.run(execute_ingestion(None, None, None, 0, provider="hiringant"))
    assert snapshot() == before
    assert {path: path.read_bytes() for path in store.root.parent.rglob("*") if path.is_file()} == files
