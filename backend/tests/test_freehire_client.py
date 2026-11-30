import pytest

from backend.app.mcp.freehire_client import FreehireAuthenticationError, FreehireClient


@pytest.mark.asyncio
async def test_missing_token_status() -> None:
    status = await FreehireClient("https://example.test/mcp").status()
    assert status.state == "authentication_required"


@pytest.mark.asyncio
async def test_auth_error_is_mapped(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(*args, **kwargs):
        raise FreehireAuthenticationError("auth required")

    client = FreehireClient("https://example.test/mcp", token="test")
    monkeypatch.setattr(client, "list_tools", fail)
    status = await client.status()
    assert status.state == "authentication_required"
