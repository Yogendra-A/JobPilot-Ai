from urllib.parse import parse_qs

import httpx
import pytest
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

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
