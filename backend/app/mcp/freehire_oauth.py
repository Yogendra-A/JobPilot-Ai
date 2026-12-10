"""JobPilot's independent Windows OAuth grant and browser callback."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import subprocess
import time
import webbrowser
from collections.abc import AsyncGenerator
from contextlib import aclosing
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs, urlsplit
from weakref import WeakKeyDictionary, WeakValueDictionary

import httpx
from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthMetadata, OAuthToken
from pydantic import AnyUrl, ValidationError

ORIGIN = "https://freehire.me"
ENDPOINT = f"{ORIGIN}/api/v1/mcp"
CALLBACK_PATH = "/callback"
LOGIN_TIMEOUT = 180

# The SDK logs exception text for some OAuth parsing failures. Use the sanitized
# integration errors instead, since parser diagnostics may contain secret values.
_sdk_oauth_log = logging.getLogger("mcp.client.auth.oauth2")
_sdk_oauth_log.addHandler(logging.NullHandler())
_sdk_oauth_log.propagate = False


class CredentialError(RuntimeError):
    """The local grant cannot be used."""


_grant_locks = WeakKeyDictionary()
_oauth_locks = WeakKeyDictionary()


async def _grant_io(operation, *args, **kwargs):
    """Wait for in-flight filesystem or DPAPI work before propagating cancellation."""
    worker = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not worker.cancelled():
            worker.exception()
        raise


class WindowsOAuthStorage:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _lock(self, registry=_grant_locks) -> asyncio.Lock:
        locks = registry.setdefault(asyncio.get_running_loop(), WeakValueDictionary())
        key = os.path.normcase(os.path.abspath(self.path))
        if (lock := locks.get(key)) is None:
            locks[key] = lock = asyncio.Lock()
        return lock

    async def _crypt(self, value: bytes, operation: str) -> bytes:
        # Stdin/stdout are private pipes. DPAPI binds the ciphertext to this Windows user.
        command = (
            "Add-Type -AssemblyName System.Security; "
            "$bytes = [Convert]::FromBase64String([Console]::In.ReadToEnd().Trim()); "
            "[Console]::Write([Convert]::ToBase64String("
            f"[Security.Cryptography.ProtectedData]::{operation}("
            "$bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)))"
        )
        if os.name != "nt":
            raise CredentialError("OAuth credential storage requires Windows DPAPI.")
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        try:
            result = await _grant_io(
                subprocess.run,
                [
                    str(powershell), "-NoProfile", "-NonInteractive",
                    "-Command", "$ErrorActionPreference = 'Stop'; " + command,
                ],
                input=base64.b64encode(value), capture_output=True, check=True,
                timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            return base64.b64decode(result.stdout, validate=True)
        except (OSError, subprocess.SubprocessError, ValueError):
            raise CredentialError("Windows DPAPI could not process the JobPilot OAuth grant.") from None

    async def _read(self) -> dict:
        try:
            try:
                encrypted = await _grant_io(self.path.read_bytes)
            except FileNotFoundError:
                return {}
            data = json.loads(await self._crypt(encrypted, "Unprotect"))
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (OSError, ValueError):
            raise CredentialError("JobPilot could not read its encrypted OAuth grant.") from None

    async def _write(self, data: dict) -> None:
        encrypted = await self._crypt(json.dumps(data).encode(), "Protect")
        try:
            await _grant_io(self._replace, encrypted)
        except OSError:
            raise CredentialError("JobPilot could not save its encrypted OAuth grant.") from None

    def _replace(self, encrypted: bytes) -> None:
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as file:
                temporary = Path(file.name)
                file.write(encrypted)
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    async def get_tokens(self) -> OAuthToken | None:
        return self._tokens(await self._read())

    @staticmethod
    def _tokens(data: dict) -> OAuthToken | None:
        if "tokens" not in data:
            return None
        try:
            token = OAuthToken.model_validate(data["tokens"])
            if data.get("expires_at") is not None:
                token.expires_in = max(0, int(data["expires_at"] - time.time()))
            return token
        except (ValidationError, TypeError):
            raise CredentialError("JobPilot's saved OAuth token record is invalid.") from None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        await self._save_tokens(tokens)

    async def _save_tokens(self, tokens: OAuthToken, *, expected: dict | None = None) -> bool:
        async with self._lock():
            data = await self._read()
            if expected is not None and data != expected:
                return False
            if not tokens.refresh_token:
                tokens.refresh_token = (data.get("tokens") or {}).get("refresh_token")
            data["tokens"] = tokens.model_dump(mode="json")
            data["expires_at"] = time.time() + tokens.expires_in if tokens.expires_in is not None else None
            await self._write(data)
            return True

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self._client_info(await self._read())

    @staticmethod
    def _client_info(data: dict) -> OAuthClientInformationFull | None:
        try:
            return OAuthClientInformationFull.model_validate(data["client"]) if "client" in data else None
        except ValidationError:
            raise CredentialError("JobPilot's saved OAuth client registration is invalid.") from None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        async with self._lock():
            data = await self._read()
            data["client"] = client_info.model_dump(mode="json")
            await self._write(data)


class FreehireOAuthProvider(OAuthClientProvider):
    async def _load_grant(self, storage: WindowsOAuthStorage) -> dict:
        data = await storage._read()
        tokens = storage._tokens(data)
        client = storage._client_info(data)
        if client != self.context.client_info or (tokens and self.context.oauth_metadata is None):
            self._initialized = False
        if not tokens or data.get("expires_at") is not None:
            self.context.token_expiry_time = data.get("expires_at") if tokens else None
        elif self.context.current_tokens != tokens:
            # Older records can carry a relative lifetime without a timestamp.
            self.context.update_token_expiry(tokens)
            if tokens.expires_in == 0:
                self.context.token_expiry_time = time.time() - 1
        self.context.current_tokens = tokens
        self.context.client_info = client
        return data

    async def _auth_flow(self, request: httpx.Request) -> AsyncGenerator[httpx.Request, httpx.Response]:
        storage = self.context.storage
        # The SDK's lock is per client. Coordinate its flow across clients
        # sharing the grant, including the refresh decision and commit.
        async with storage._lock(_oauth_locks):
            self._grant_snapshot = await self._load_grant(storage)
            try:
                async with aclosing(super()._auth_flow(request)) as flow:
                    outgoing = await anext(flow)
                    while True:
                        outgoing = await flow.asend((yield outgoing))
            except StopAsyncIteration:
                return
            finally:
                self._grant_snapshot = None

    async def _handle_refresh_response(self, response: httpx.Response) -> bool:
        if response.status_code != 200:
            return await super()._handle_refresh_response(response)
        try:
            tokens = OAuthToken.model_validate_json(await response.aread())
        except ValidationError:
            return await super()._handle_refresh_response(response)
        storage = self.context.storage
        if await storage._save_tokens(tokens, expected=self._grant_snapshot):
            self.context.current_tokens = tokens
            self.context.update_token_expiry(tokens)
        else:
            await self._load_grant(storage)
            if not self.context.is_token_valid():
                raise CredentialError("The saved Freehire OAuth grant changed during refresh.")
        return True

    async def _initialize(self) -> None:
        # The coordinated flow loaded the persisted grant, including expiry.
        self._initialized = False
        if not self.context.current_tokens:
            self._initialized = True
            return
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{ORIGIN}/.well-known/oauth-authorization-server")
            response.raise_for_status()
        try:
            metadata = OAuthMetadata.model_validate(response.json())
        except ValueError:
            raise CredentialError("Freehire returned invalid OAuth server metadata.") from None
        endpoint = urlsplit(str(metadata.token_endpoint))
        if str(metadata.issuer).rstrip("/") != ORIGIN or (endpoint.scheme, endpoint.netloc) != ("https", "freehire.me"):
            raise CredentialError("Freehire OAuth metadata advertised an unexpected issuer or token endpoint.")
        self.context.oauth_metadata = metadata
        self._initialized = True


def create_provider(storage: WindowsOAuthStorage, port: int = 8765, **handlers) -> FreehireOAuthProvider:
    return FreehireOAuthProvider(
        server_url=ENDPOINT,
        client_metadata=OAuthClientMetadata(
            client_name="JobPilot AI", redirect_uris=[AnyUrl(f"http://127.0.0.1:{port}{CALLBACK_PATH}")],
            grant_types=["authorization_code", "refresh_token"], response_types=["code"],
            token_endpoint_auth_method="none",
        ),
        storage=storage, **handlers,
    )


async def authorize(storage: WindowsOAuthStorage, port: int) -> None:
    from .freehire_client import FreehireClient

    result: asyncio.Future[tuple[str, str | None]] = asyncio.get_running_loop().create_future()
    expected_state: str | None = None

    async def receive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        accepted = False
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
            parts = line.decode("ascii").split()
            if len(parts) == 3 and parts[0] == "GET":
                request = urlsplit(parts[1])
                params = parse_qs(request.query)
                state = params.get("state", [None])[0]
                if request.path == CALLBACK_PATH and expected_state and state == expected_state and not result.done():
                    if params.get("code"):
                        result.set_result((params["code"][0], state))
                        accepted = True
                    elif params.get("error"):
                        result.set_exception(CredentialError("Freehire authorization was denied or cancelled."))
            status = "200 OK" if accepted else "400 Bad Request"
            body = b"Callback received. Check the JobPilot terminal." if accepted else b"Invalid OAuth callback."
            writer.write(f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
            await writer.drain()
        except (ValueError, OSError, TimeoutError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    async def redirect(url: str) -> None:
        nonlocal expected_state
        expected_state = parse_qs(urlsplit(url).query).get("state", [None])[0]
        if (urlsplit(url).scheme, urlsplit(url).netloc) != ("https", "freehire.me"):
            raise CredentialError("Freehire advertised an unexpected authorization endpoint.")
        print(f"Approve JobPilot AI in your browser, or open this authorization URL:\n{url}", flush=True)
        await asyncio.to_thread(webbrowser.open, url)

    async def callback() -> tuple[str, str | None]:
        try:
            return await asyncio.wait_for(result, 150)
        except TimeoutError:
            raise CredentialError("Freehire browser approval did not complete within 150 seconds.") from None

    try:
        server = await asyncio.start_server(receive, "127.0.0.1", port, limit=8192)
    except OSError:
        raise CredentialError(f"Could not listen on 127.0.0.1:{port} for the OAuth callback.") from None
    async with server:
        provider = create_provider(storage, port, redirect_handler=redirect, callback_handler=callback)
        client = FreehireClient(ENDPOINT, timeout=LOGIN_TIMEOUT, max_retries=0, auth=provider)
        await client.list_tools()

