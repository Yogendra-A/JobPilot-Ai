from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx
from mcp import ClientSession
from mcp.client.auth import OAuthFlowError
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, Tool

from .freehire_oauth import CredentialError

T = TypeVar("T")


class FreehireError(RuntimeError):
    """Base error for Freehire integration failures."""


class FreehireAuthenticationError(FreehireError):
    """A credential or user authorization is required."""


class FreehireUnavailableError(FreehireError):
    """The server could not be reached or timed out."""


class FreehireRateLimitError(FreehireUnavailableError):
    """Freehire throttled a request."""

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("Freehire rate limit exceeded (HTTP 429).")
        self.retry_after = retry_after


@dataclass(frozen=True)
class FreehireStatus:
    state: str
    detail: str
    tool_count: int = 0


def _causes(error: BaseException) -> Iterator[BaseException]:
    yield error
    if isinstance(error, BaseExceptionGroup):
        for cause in error.exceptions:
            yield from _causes(cause)


def _classified(error: Exception, operation: str, timeout: float) -> FreehireError:
    for cause in _causes(error):
        if isinstance(cause, FreehireError):
            return cause
        if isinstance(cause, CredentialError):
            return FreehireAuthenticationError(str(cause))
        if isinstance(cause, OAuthFlowError):
            if "No redirect handler provided" in str(cause):
                return FreehireAuthenticationError("JobPilot OAuth approval is required. Run the standalone login command.")
            status = re.search(r"\b(?:401|403|400|404|429|500|502|503|504)\b", str(cause))
            suffix = f" (HTTP {status.group()})" if status else ""
            return FreehireAuthenticationError(f"Freehire OAuth failed during {operation}: {type(cause).__name__}{suffix}.")
        if isinstance(cause, httpx.HTTPStatusError):
            code = cause.response.status_code
            if code in (401, 403):
                return FreehireAuthenticationError(f"Freehire rejected credentials during {operation} (HTTP {code}).")
            if code == 429:
                retry = cause.response.headers.get("Retry-After", "")
                return FreehireRateLimitError(float(retry) if retry.isdecimal() else None)
            if code in (502, 503, 504):
                return FreehireUnavailableError(f"Freehire {operation} failed (HTTP {code}).")
            return FreehireError(f"Freehire {operation} failed (HTTP {code}).")
        if isinstance(cause, (TimeoutError, httpx.TimeoutException)):
            return FreehireUnavailableError(f"Freehire {operation} timed out after {timeout:g}s.")
        if isinstance(cause, httpx.TransportError):
            return FreehireUnavailableError(f"Freehire {operation} network failure ({type(cause).__name__}).")
    return FreehireError(f"Freehire {operation} failed ({type(error).__name__}).")


def retry_delay(failure: FreehireError, attempt: int, max_retries: int, timeout: float) -> float | None:
    if not isinstance(failure, FreehireUnavailableError) or attempt >= max_retries:
        return None
    delay = min(8.0, 0.5 * (2**attempt))
    if isinstance(failure, FreehireRateLimitError):
        delay = max(1.0, failure.retry_after if failure.retry_after is not None else delay)
        if delay >= timeout:
            return None
    return delay


class FreehireClient:
    """Read-only calls over the official Streamable HTTP MCP transport."""

    def __init__(
        self, url: str, token: str | None = None, timeout: float = 20.0,
        max_retries: int = 2, *, auth: httpx.Auth | None = None,
    ) -> None:
        self.url = url
        self._token = token
        self._auth = auth
        self.timeout = timeout
        self.max_retries = max_retries

    async def _run(self, operation: str, callback: Callable[[ClientSession], Awaitable[T]]) -> T:
        if not self._auth and not self._token:
            raise FreehireAuthenticationError("No standalone Freehire grant configured. Run the standalone login command.")
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        for attempt in range(self.max_retries + 1):
            try:
                async with asyncio.timeout(self.timeout):
                    async with httpx.AsyncClient(headers=headers, auth=self._auth, timeout=min(20, self.timeout)) as http:
                        async with streamable_http_client(self.url, http_client=http) as (read, write, _):
                            async with ClientSession(read, write) as session:
                                await session.initialize()
                                return await callback(session)
            except Exception as exc:
                failure = _classified(exc, operation, self.timeout)
            delay = retry_delay(failure, attempt, self.max_retries, self.timeout)
            if delay is None:
                raise failure from None
            await asyncio.sleep(delay)
        raise AssertionError("Retry loop did not execute")

    async def list_tools(self) -> list[Tool]:
        async def discover(session: ClientSession) -> list[Tool]:
            tools: list[Tool] = []
            cursor = None
            seen: set[str] = set()
            while True:
                result = await session.list_tools(cursor=cursor)
                tools.extend(result.tools)
                cursor = result.nextCursor
                if not cursor:
                    return tools
                if cursor in seen:
                    raise FreehireError("Freehire repeated a tool-discovery cursor.")
                seen.add(cursor)
        return await self._run("tool discovery", discover)

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
        async def call(session: ClientSession) -> CallToolResult:
            result = await session.call_tool(name, arguments or {})
            if result.isError:
                message = " ".join(item.text for item in result.content if item.type == "text")
                if re.search(r"\b(?:401|403|unauthorized|forbidden|not authenticated)\b", message, re.I):
                    raise FreehireAuthenticationError(f"Freehire rejected authentication for {name}.")
                if re.search(r"\b(?:429|rate limit|too many requests)\b", message, re.I):
                    raise FreehireRateLimitError()
                raise FreehireError(f"Freehire MCP reported a tool error for {name}.")
            return result
        return await self._run(name, call)

    async def status(self) -> FreehireStatus:
        try:
            tools = await self.list_tools()
            return FreehireStatus("connected", "Authenticated MCP session initialized.", len(tools))
        except FreehireAuthenticationError as exc:
            return FreehireStatus("authentication_required", str(exc))
        except FreehireUnavailableError as exc:
            return FreehireStatus("unavailable", str(exc))
        except FreehireError as exc:
            return FreehireStatus("error", str(exc))
