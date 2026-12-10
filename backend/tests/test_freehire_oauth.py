from urllib.parse import parse_qs

import asyncio
import json
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pytest
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from backend.app.config import PROJECT_ROOT
from backend.app.mcp import freehire_oauth as oauth


@pytest.mark.asyncio
async def test_saved_expiry_refresh_endpoint_and_rotation(monkeypatch):
    state = {}
    storage = oauth.WindowsOAuthStorage(oauth.Path("unused-in-mock.dpapi"))

    async def read():
        return state.copy()

    async def write(data):
        state.update(data)

    monkeypatch.setattr(storage, "_read", read)
    monkeypatch.setattr(storage, "_write", write)
    await storage.set_client_info(OAuthClientInformationFull(client_id="mock-client", redirect_uris=["http://127.0.0.1:8765/callback"], token_endpoint_auth_method="none"))
    await storage.set_tokens(OAuthToken(access_token="old", token_type="Bearer", expires_in=1, refresh_token="refresh"))
    state["expires_at"] = 1
    auth = oauth.create_provider(storage)
    original = httpx.AsyncClient
    exchange = []

    def transport(request):
        exchange.append(request.url.path)
        if request.url.path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={
                "issuer": oauth.ORIGIN, "authorization_endpoint": f"{oauth.ORIGIN}/api/v1/oauth/authorize",
                "token_endpoint": f"{oauth.ORIGIN}/api/v1/oauth/token",
                "response_types_supported": ["code"],
            })
        if request.url.path == "/api/v1/oauth/token":
            assert parse_qs(request.content.decode())["refresh_token"] == ["refresh"]
            return httpx.Response(200, json={"access_token": "new", "token_type": "Bearer", "expires_in": 60})
        assert request.headers["authorization"] == "Bearer new"
        return httpx.Response(200)

    mock_transport = httpx.MockTransport(transport)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=mock_transport, **kwargs))
    async with httpx.AsyncClient(auth=auth) as client:
        response = await client.post(oauth.ENDPOINT)
    assert response.status_code == 200
    assert exchange == ["/.well-known/oauth-authorization-server", "/api/v1/oauth/token", "/api/v1/mcp"]
    saved = await storage.get_tokens()
    assert saved.access_token == "new"
    assert saved.refresh_token == "refresh"
    assert saved.expires_in > 0


@pytest.mark.asyncio
async def test_independent_oauth_registration_and_code_exchange(monkeypatch):
    state = {}
    storage = oauth.WindowsOAuthStorage(oauth.Path("unused-in-mock.dpapi"))
    authorization = {}

    async def read():
        return state.copy()

    async def write(data):
        state.update(data)

    async def redirect(url):
        authorization.update(parse_qs(httpx.URL(url).query.decode()))
        assert authorization["code_challenge_method"] == ["S256"]
        assert authorization["redirect_uri"] == ["http://127.0.0.1:8765/callback"]

    async def callback():
        return "mock-code", authorization["state"][0]

    monkeypatch.setattr(storage, "_read", read)
    monkeypatch.setattr(storage, "_write", write)

    def transport(request):
        path = request.url.path
        if path == "/.well-known/oauth-protected-resource/api/v1/mcp":
            return httpx.Response(200, json={"resource": oauth.ENDPOINT, "authorization_servers": [oauth.ORIGIN]})
        if path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={
                "issuer": oauth.ORIGIN,
                "authorization_endpoint": f"{oauth.ORIGIN}/api/v1/oauth/authorize",
                "token_endpoint": f"{oauth.ORIGIN}/api/v1/oauth/token",
                "registration_endpoint": f"{oauth.ORIGIN}/api/v1/oauth/register",
                "response_types_supported": ["code"], "code_challenge_methods_supported": ["S256"],
            })
        if path == "/api/v1/oauth/register":
            return httpx.Response(201, json={
                "client_id": "jobpilot-mock", "token_endpoint_auth_method": "none",
                "redirect_uris": ["http://127.0.0.1:8765/callback"],
            })
        if path == "/api/v1/oauth/token":
            body = parse_qs(request.content.decode())
            assert body["code"] == ["mock-code"]
            assert body["client_id"] == ["jobpilot-mock"]
            assert "code_verifier" in body
            return httpx.Response(200, json={"access_token": "jobpilot-access", "token_type": "Bearer", "expires_in": 60})
        assert path == "/api/v1/mcp"
        if request.headers.get("authorization") == "Bearer jobpilot-access":
            return httpx.Response(200)
        return httpx.Response(401, headers={
            "WWW-Authenticate": f'Bearer resource_metadata="{oauth.ORIGIN}/.well-known/oauth-protected-resource/api/v1/mcp"',
        })

    provider = oauth.create_provider(storage, redirect_handler=redirect, callback_handler=callback)
    async with httpx.AsyncClient(auth=provider, transport=httpx.MockTransport(transport)) as http:
        assert (await http.post(oauth.ENDPOINT)).status_code == 200
    assert (await storage.get_client_info()).client_id == "jobpilot-mock"
    assert (await storage.get_tokens()).access_token == "jobpilot-access"


@pytest.mark.asyncio
async def test_grant_offload_preserves_atomic_format_and_serializes_concurrent_updates(monkeypatch):
    with TemporaryDirectory(dir=PROJECT_ROOT / "cache" / "temp") as directory:
        path = Path(directory) / "fixture.dpapi"
        storage, other = oauth.WindowsOAuthStorage(path), oauth.WindowsOAuthStorage(path)
        prefix = b"fixture-dpapi\0"
        loop_thread = threading.get_ident()
        calls = []

        async def crypt(data, action):
            await asyncio.sleep(0)
            if action == "Unprotect":
                assert data.startswith(prefix)
                return data[len(prefix):]
            return prefix + data

        original = Path.replace

        def replace(temporary, destination):
            if destination == path:
                calls.append((threading.get_ident(), temporary.parent, temporary.read_bytes().startswith(prefix)))
            return original(temporary, destination)

        monkeypatch.setattr(storage, "_crypt", crypt)
        monkeypatch.setattr(other, "_crypt", crypt)
        monkeypatch.setattr(Path, "replace", replace)
        assert await storage.get_tokens() is None
        token = OAuthToken(access_token="fixture-access", token_type="Bearer", refresh_token="fixture-refresh", expires_in=60)
        registration = OAuthClientInformationFull(client_id="fixture-id", redirect_uris=["http://127.0.0.1:8765/callback"])
        await asyncio.gather(storage.set_tokens(token), other.set_client_info(registration))
        payload = json.loads(path.read_bytes()[len(prefix):])
        assert set(payload) == {"tokens", "client", "expires_at"}
        assert (await storage.get_tokens()).refresh_token == "fixture-refresh"
        assert (await other.get_client_info()).client_id == "fixture-id"
        assert len(calls) == 2 and all(thread != loop_thread and parent == path.parent and encrypted
                                       for thread, parent, encrypted in calls)
        assert list(path.parent.iterdir()) == [path]

        def forbidden_replace(temporary, destination):
            raise PermissionError("synthetic filesystem failure")

        monkeypatch.setattr(Path, "replace", forbidden_replace)
        old = path.read_bytes()
        with pytest.raises(oauth.CredentialError, match="could not save"):
            await storage.set_tokens(token)
        assert path.read_bytes() == old and list(path.parent.iterdir()) == [path]
        with pytest.raises(oauth.CredentialError, match="could not read"):
            await oauth.WindowsOAuthStorage(path.parent).get_tokens()


@pytest.mark.asyncio
async def test_grant_worker_drains_on_cancellation():
    started, release = threading.Event(), threading.Event()

    def work():
        started.set()
        assert release.wait(2)

    task = asyncio.create_task(oauth._grant_io(work))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["concurrent", "superseded", "cancelled"])
async def test_independent_oauth_clients_coordinate_refresh_and_preserve_latest_grant(monkeypatch, scenario):
    async def crypt(self, data, action):
        return data[::-1]

    monkeypatch.setattr(oauth.WindowsOAuthStorage, "_crypt", crypt)
    actual_client = httpx.AsyncClient
    started, release = asyncio.Event(), asyncio.Event()
    refreshes, resource_headers = [], []

    async def exchange(request):
        if request.url.path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={
                "issuer": oauth.ORIGIN, "authorization_endpoint": f"{oauth.ORIGIN}/api/v1/oauth/authorize",
                "token_endpoint": f"{oauth.ORIGIN}/api/v1/oauth/token", "response_types_supported": ["code"],
            })
        if request.url.path == "/api/v1/oauth/token":
            refreshes.extend(parse_qs(request.content.decode())["refresh_token"])
            started.set()
            await release.wait()
            return httpx.Response(200, json={
                "access_token": "fixture-rotated", "token_type": "Bearer", "expires_in": 60,
                "refresh_token": "fixture-rotated-refresh",
            })
        assert str(request.url) == oauth.ENDPOINT
        resource_headers.append(request.headers["authorization"])
        return httpx.Response(200)

    transport = httpx.MockTransport(exchange)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: actual_client(transport=transport, **kw))
    with TemporaryDirectory(dir=PROJECT_ROOT / "cache" / "temp") as directory:
        path = Path(directory) / "grant.dpapi"
        first, second = oauth.WindowsOAuthStorage(path), oauth.WindowsOAuthStorage(path)
        await first.set_client_info(OAuthClientInformationFull(
            client_id="fixture-client", redirect_uris=["http://127.0.0.1:8765/callback"],
        ))
        grant = json.loads(path.read_bytes()[::-1])
        grant.update(tokens={"access_token": "fixture-expired", "token_type": "Bearer",
                             "refresh_token": "fixture-original-refresh", "expires_in": 60}, expires_at=1)
        path.write_bytes(json.dumps(grant).encode()[::-1])

        async def send(storage):
            async with httpx.AsyncClient(auth=oauth.create_provider(storage)) as client:
                return await client.post(oauth.ENDPOINT)

        async with asyncio.timeout(5):
            outgoing = asyncio.create_task(send(first))
            waiter = None
            try:
                await started.wait()
                waiter = asyncio.create_task(send(second))
                await asyncio.sleep(0)
                if scenario == "superseded":
                    await second.set_tokens(OAuthToken(access_token="fixture-newer", token_type="Bearer",
                                                       expires_in=60, refresh_token="fixture-newer-refresh"))
                if scenario == "cancelled":
                    outgoing.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await outgoing
                release.set()
                assert (await waiter).status_code == 200
                if scenario != "cancelled":
                    assert (await outgoing).status_code == 200
            finally:
                release.set()
                await asyncio.gather(outgoing, *([waiter] if waiter else []), return_exceptions=True)

        expected_access = "fixture-newer" if scenario == "superseded" else "fixture-rotated"
        expected_requests = 2 if scenario == "cancelled" else 1
        assert refreshes == ["fixture-original-refresh"] * expected_requests
        assert resource_headers == [f"Bearer {expected_access}"] * (1 if scenario == "cancelled" else 2)
        saved = await second.get_tokens()
        assert saved.access_token == expected_access and saved.refresh_token == expected_access + "-refresh"
        assert set(json.loads(path.read_bytes()[::-1])) == {"tokens", "client", "expires_at"}
