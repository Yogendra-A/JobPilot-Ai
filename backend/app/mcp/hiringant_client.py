"""Request-scoped, public HiringAnt MCP calls."""
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
from math import ceil
from time import monotonic
from typing import Any, Literal

import httpx
from jsonschema import ValidationError, validate
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from ..discovery_policy import DiscoveryError

ENDPOINT = "https://api.hiringant.ai/mcp/public"
ToolName = Literal["search_jobs", "get_job", "get_company"]
TOOLS = frozenset(("search_jobs", "get_job", "get_company"))
_private_call = ContextVar("hiringant_private_call", default=False)


class _PrivateCallFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _private_call.get()


# The SDK can include raw messages and parsing errors in its transport logs.
for _name in ("mcp.client.streamable_http", "client", "mcp.shared.tool_name_validation", "httpx",
              "httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy"):
    logging.getLogger(_name).addFilter(_PrivateCallFilter())


def retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(int(value)) if value.isascii() and value.isdecimal() else max(
            0.0, (parsedate_to_datetime(value).astimezone(timezone.utc) - datetime.now(timezone.utc)).total_seconds(),
        )
    except (TypeError, ValueError, OverflowError):
        return None


class HiringAntClient:
    """One tool call per session, zero application retries, metadata-only cooldown."""

    def __init__(self) -> None:
        self._next_request = 0.0
        self._cooldown = 0.0

    async def call(self, name: ToolName, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in TOOLS:
            raise DiscoveryError("provider_policy_denied")
        now = monotonic()
        if now < self._cooldown:
            raise DiscoveryError("rate_limited", ceil(self._cooldown - now))
        if now < self._next_request:
            raise DiscoveryError("client_pacing", ceil(self._next_request - now))
        self._next_request = now + 1.0
        token = _private_call.set(True)
        failure: DiscoveryError | None = None
        requests = 0

        async def observe(response: httpx.Response) -> None:
            nonlocal failure
            if response.status_code == 429:
                delay = retry_after_seconds(response.headers.get("Retry-After"))
                delay = max(1.0, delay if delay is not None else 5.0)
                self._cooldown = max(self._cooldown, monotonic() + delay)
                failure = DiscoveryError("rate_limited", ceil(delay))
            elif response.status_code in (401, 403) and failure is None:
                failure = DiscoveryError("public_access_rejected")

        async def guard(request: httpx.Request) -> None:
            nonlocal requests
            if monotonic() < self._cooldown:
                raise DiscoveryError("rate_limited", ceil(self._cooldown - monotonic()))
            # Includes SDK protocol traffic such as initialization and session termination.
            if requests >= 6:
                raise DiscoveryError("client_request_limit")
            requests += 1

        try:
            async with httpx.AsyncClient(timeout=6, follow_redirects=False, trust_env=False,
                                         event_hooks={"response": [observe], "request": [guard]}) as http:
                async with streamable_http_client(ENDPOINT, http_client=http) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        listing = await session.list_tools()
                        schemas = {tool.name: tool.inputSchema for tool in listing.tools if tool.name in TOOLS}
                        schema = schemas.get(name)
                        if schema is None or arguments.keys() - schema.get("properties", {}).keys():
                            raise DiscoveryError("schema_changed")
                        try:
                            validate(arguments, schema)
                        except ValidationError:
                            raise DiscoveryError("schema_changed") from None
                        result = await session.call_tool(name, arguments)
                        if result.isError:
                            raise DiscoveryError("provider_tool_error")
                        payload = result.structuredContent
                        if payload is None and len(result.content) == 1 and result.content[0].type == "text":
                            try:
                                payload = json.loads(result.content[0].text)
                            except ValueError:
                                pass
                        if not isinstance(payload, dict):
                            raise DiscoveryError("invalid_provider_response")
            if failure:
                raise failure
            return payload
        except Exception as exc:
            if failure:
                raise failure from None
            # AnyIO can wrap exceptions raised inside the SDK's task group.
            pending = [exc]
            while pending:
                cause = pending.pop()
                if isinstance(cause, DiscoveryError):
                    raise DiscoveryError(cause.code, cause.retry_after) from None
                if isinstance(cause, BaseExceptionGroup):
                    pending.extend(cause.exceptions)
            raise DiscoveryError("provider_unavailable") from None
        finally:
            _private_call.reset(token)
