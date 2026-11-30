from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal

import httpx
from jsonschema import ValidationError, validate
from pydantic import BaseModel, ConfigDict, Field

from ..config import Settings
from .freehire_client import (
    FreehireAuthenticationError, FreehireClient, FreehireError, FreehireUnavailableError, _classified,
    retry_delay,
)
from .freehire_oauth import ENDPOINT, WindowsOAuthStorage, create_provider

TOOLS = ("get_profile", "search_jobs", "get_job", "check_jobs_open")
Payload = dict[str, Any]
Source = Literal["freehire_mcp", "freehire_rest"]


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1)
    cities: list[str] | None = None
    countries: list[str] | None = None
    work_mode: Literal["remote", "hybrid", "onsite"] | None = None
    seniority: list[Literal["intern", "junior", "middle", "senior", "lead", "staff", "principal", "c_level"]] | None = None
    employment_type: list[Literal["full_time", "part_time", "contract", "internship"]] | None = None
    posted_within_days: Literal[3, 7, 14, 30] = 3
    limit: int = Field(default=30, ge=1, le=100)


@dataclass(frozen=True)
class Job:
    slug: str
    source: Source
    data: Payload

    @property
    def description(self) -> str:
        description = self.data.get("description")
        if not isinstance(description, str) or not description.strip():
            raise FreehireError("Freehire job detail did not contain a complete description.")
        return description

    @property
    def summary(self) -> Payload:
        return {
            "slug": self.slug, "source": self.source, "catalog_source": self.data.get("source"),
            **{key: self.data.get(key) for key in ("title", "company", "location", "posted_at", "apply_url")},
        }


@dataclass(frozen=True)
class SearchResults:
    jobs: list[Job]
    pages: int
    total: int | None
    total_is_lower_bound: bool
    source: Source
    mcp_failure: str | None = None


def make_client(settings: Settings) -> FreehireClient:
    if settings.freehire_mcp_url != ENDPOINT:
        # The grant is scoped to the canonical Freehire resource.
        return FreehireClient(settings.freehire_mcp_url, timeout=settings.freehire_timeout_seconds)
    provider = None
    token = settings.freehire_token
    if not token and settings.freehire_grant_path.exists():
        provider = create_provider(WindowsOAuthStorage(settings.freehire_grant_path), settings.freehire_callback_port)
    return FreehireClient(
        ENDPOINT, token, settings.freehire_timeout_seconds, settings.freehire_max_retries, auth=provider,
    )


class SearchSession:
    def __init__(self, client: FreehireClient, detail_concurrency: int = 2) -> None:
        if not 1 <= detail_concurrency <= 4:
            raise ValueError("Detail concurrency must be between 1 and 4.")
        self.client = client
        self.schemas: dict[str, Payload] = {}
        self._discover_lock = asyncio.Lock()
        self._detail_slots = asyncio.Semaphore(detail_concurrency)
        self._detail_locks: dict[str, asyncio.Lock] = {}
        self._detail_cache: dict[str, Job] = {}
        self._request_lock = asyncio.Lock()
        self._last_request = 0.0
        self.requests = 0

    async def discover(self) -> None:
        async with self._discover_lock:
            if self.schemas:
                return
            self.requests += 1
            tools = {tool.name: tool for tool in await self.client.list_tools()}
            missing = set(TOOLS) - tools.keys()
            if missing:
                raise FreehireError(f"Freehire MCP is missing required tools: {', '.join(sorted(missing))}.")
            self.schemas = {
                name: {"input": tools[name].inputSchema, "output": tools[name].outputSchema} for name in TOOLS
            }

    def _validate_arguments(self, name: str, arguments: Payload) -> None:
        schema = self.schemas[name]
        properties = schema["input"].get("properties", {})
        unsupported = arguments.keys() - properties.keys()
        if unsupported:
            raise FreehireError(f"Freehire {name} does not advertise parameters: {', '.join(sorted(unsupported))}.")
        try:
            validate(arguments, schema["input"])
        except ValidationError as exc:
            field = ".".join(map(str, exc.absolute_path)) or "request"
            raise FreehireError(f"Freehire {name} rejected local validation of {field} ({exc.validator}).") from None

    async def validate_search(self, filters: SearchFilters, *, offset: int = 0) -> None:
        await self.discover()
        self._validate_arguments("search_jobs", {**filters.model_dump(exclude_none=True), "offset": offset})

    async def _call(self, name: str, *, tolerate_search_rows: bool = False, **arguments: Any) -> Payload:
        await self.discover()
        self._validate_arguments(name, arguments)
        async with self._request_lock:
            await asyncio.sleep(max(0.0, 0.5 - (monotonic() - self._last_request)))
            self._last_request = monotonic()
        self.requests += 1
        result = await self.client.call_tool(name, arguments)
        payload = result.structuredContent
        if payload is None:
            blocks = [block.text for block in result.content if block.type == "text"]
            try:
                payload = json.loads(blocks[0]) if len(blocks) == 1 else None
            except ValueError:
                payload = None
        if not isinstance(payload, dict):
            raise FreehireError(f"Freehire {name} did not return an object.")
        output_schema = self.schemas[name]["output"]
        if output_schema:
            if tolerate_search_rows and "jobs" in output_schema.get("properties", {}):
                properties = output_schema["properties"]
                output_schema = {**output_schema, "properties": {
                    **properties, "jobs": {**properties["jobs"], "items": {}},
                }}
            try:
                validate(payload, output_schema)
            except ValidationError:
                raise FreehireError(f"Freehire {name} returned data outside its advertised output schema.") from None
        return payload

    async def search_page(self, filters: SearchFilters, offset: int) -> Payload:
        return await self._call(
            "search_jobs", tolerate_search_rows=True, **filters.model_dump(exclude_none=True), offset=offset,
        )

    async def get_profile(self) -> Payload:
        return await self._call("get_profile")

    async def search(self, filters: SearchFilters, *, max_pages: int = 1) -> SearchResults:
        async def page(offset: int) -> tuple[list, Payload]:
            payload = await self._call("search_jobs", **filters.model_dump(exclude_none=True), offset=offset)
            if payload.get("ignored_params"):
                raise FreehireError("Freehire MCP ignored one or more search parameters.")
            return _rows(payload, "jobs"), payload

        return await _paginate(page, "slug", filters.limit, max_pages, "freehire_mcp")

    async def get_job(self, slug: str) -> Job:
        if not slug.strip():
            raise ValueError("A Freehire job slug is required.")
        async with self._detail_locks.setdefault(slug, asyncio.Lock()):
            if slug not in self._detail_cache:
                async with self._detail_slots:
                    payload = await self._call("get_job", slug=slug)
                job = Job(slug, "freehire_mcp", payload)
                _ = job.description
                self._detail_cache[slug] = job
            return self._detail_cache[slug]

    async def details(self, slugs: list[str]) -> list[Job]:
        unique = dict.fromkeys(slugs)
        results = await asyncio.gather(*(self.get_job(slug) for slug in unique), return_exceptions=True)
        jobs: list[Job] = []
        for result in results:
            if isinstance(result, BaseException):
                raise result
            jobs.append(result)
        return jobs

    async def check_jobs_open(self, slugs: list[str]) -> Payload:
        unique = list(dict.fromkeys(slugs))
        if not 1 <= len(unique) <= 50 or any(not slug.strip() for slug in unique):
            raise ValueError("Provide 1 to 50 distinct Freehire job slugs.")
        return await self._call("check_jobs_open", slugs=unique)


def _rows(payload: Payload, field: str) -> list:
    if field not in payload:
        raise FreehireError(f"Freehire response omitted {field}.")
    rows = payload[field]
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise FreehireError(f"Freehire response field {field} must be a list.")
    return rows


async def _paginate(
    page: Callable[[int], Awaitable[tuple[list, Payload]]], slug_key: str, limit: int,
    max_pages: int, source: Source,
) -> SearchResults:
    if not 1 <= max_pages <= 20:
        raise ValueError("Request between 1 and 20 pages.")
    jobs: dict[str, Job] = {}
    offset = 0
    for number in range(1, max_pages + 1):
        rows, metadata = await page(offset)
        if "offset" in metadata and metadata["offset"] != offset:
            raise FreehireError("Freehire returned an unexpected page offset.")
        total = metadata.get("total")
        if total is not None and type(total) is not int:
            raise FreehireError("Freehire returned an invalid search total.")
        lower = metadata.get("total_is_lower_bound") is True
        for row in rows:
            slug = row.get(slug_key) if isinstance(row, dict) else None
            if not isinstance(slug, str) or not slug:
                raise FreehireError("Freehire search result did not have a usable job slug.")
            jobs.setdefault(slug, Job(slug, source, row))
        offset += len(rows)
        if len(rows) < limit or (total is not None and not lower and offset >= total):
            break
    return SearchResults(list(jobs.values()), number, total, lower, source)


async def search_with_fallback(
    session: SearchSession, filters: SearchFilters, *, allow_rest: bool = False, max_pages: int = 1,
) -> SearchResults:
    try:
        return await session.search(filters, max_pages=max_pages)
    except (FreehireAuthenticationError, FreehireUnavailableError) as exc:
        if not allow_rest:
            raise
        failure = f"{type(exc).__name__}: {exc}"

    try:
        result = await _search_rest(filters, max_pages, session.client.timeout, session.client.max_retries)
    except FreehireError as exc:
        raise FreehireError(f"MCP failed ({failure}). REST fallback also failed ({type(exc).__name__}: {exc}).") from None
    return SearchResults(result.jobs, result.pages, result.total, result.total_is_lower_bound, result.source, failure)


async def _search_rest(filters: SearchFilters, max_pages: int, timeout: float, max_retries: int) -> SearchResults:
    async with httpx.AsyncClient(timeout=timeout) as client:
        async def page(offset: int) -> tuple[list, Payload]:
            values = filters.model_dump(exclude_none=True, exclude={"query"})
            params = {key: ",".join(value) if isinstance(value, list) else value for key, value in values.items()}
            if offset:
                await asyncio.sleep(0.5)
            for attempt in range(max_retries + 1):
                try:
                    response = await client.get(
                        "https://freehire.me/api/v1/jobs/search",
                        params={**params, "q": filters.query, "offset": offset},
                    )
                    response.raise_for_status()
                    payload = response.json()
                    break
                except (httpx.HTTPError, ValueError) as exc:
                    error = _classified(exc, "REST fallback", timeout)
                    delay = retry_delay(error, attempt, max_retries, timeout)
                    if delay is None:
                        raise error from None
                    await asyncio.sleep(delay)
            if not isinstance(payload, dict) or not isinstance(payload.get("meta"), dict):
                raise FreehireError("Freehire REST returned an unexpected search envelope.")
            metadata = payload["meta"]
            if metadata.get("ignored_params") or metadata.get("ignored_values"):
                raise FreehireError("Freehire REST ignored one or more search parameters.")
            return _rows(payload, "data"), metadata

        return await _paginate(page, "public_slug", filters.limit, max_pages, "freehire_rest")
