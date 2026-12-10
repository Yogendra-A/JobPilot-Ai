"""Search planning, database ingestion, and vacancy verification."""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from itertools import batched
from time import perf_counter
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy.exc import IntegrityError

from .config import PROJECT_ROOT
from .discovery_policy import Provider, RestrictedPersistence, require_capability, require_job_persistence
from .job_normalization import CITY_ALIASES, clean, normalize_city, normalize_job, now_utc, timestamp
from .job_repository import JobRepository
from .mcp.freehire_client import FreehireAuthenticationError, FreehireError
from .mcp.freehire_search import Job, SearchFilters, SearchSession
from .search_preferences import SearchPreferences

Role = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9 +.#&/-]*$")]
City = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
Employment = Literal["full_time", "internship", "contract", "part_time"]


class IngestionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: list[Role] = Field(default_factory=lambda: SearchPreferences().roles, min_length=1, max_length=25)
    cities: list[City] = Field(default_factory=lambda: ["Bengaluru", "Chennai"], max_length=25)
    remote_india: bool = True
    work_modes: list[Literal["onsite", "hybrid", "remote"]] | None = Field(default=None, min_length=1, max_length=3)
    employment_types: list[Employment] = Field(
        default_factory=lambda: ["full_time", "internship", "contract"], min_length=1, max_length=4,
    )
    seniority: list[Literal["intern", "junior"]] | None = Field(default_factory=lambda: ["intern", "junior"], min_length=1, max_length=2)
    posted_within_days: Literal[3, 7, 14, 30] = 3
    page_size: int = Field(default=10, ge=1, le=100)
    max_pages: int = Field(default=1, ge=1, le=20)
    detail_concurrency: int = Field(default=2, ge=1, le=4)
    detail_refresh_hours: int = Field(default=72, ge=0, le=24 * 365)

    @model_validator(mode="after")
    def require_geography(self) -> IngestionConfig:
        if not self.cities and not (self.remote_india and (self.work_modes is None or "remote" in self.work_modes)):
            raise ValueError("At least one city or Remote India is required.")
        return self


def configured_ingestion(shared_preferences: dict | None = None, /, **overrides: Any) -> IngestionConfig:
    path = PROJECT_ROOT / "config" / "search_preferences.json"
    source = json.loads(path.read_text(encoding="utf-8-sig"))
    if shared_preferences:
        source.update(shared_preferences)
        if "locations" in shared_preferences:
            source["additional_locations"] = []
    preferences = SearchPreferences.model_validate(source)
    employment = {"full-time": "full_time", "paid internship": "internship", "part-time": "part_time"}
    values = {
        "roles": preferences.roles,
        "cities": [city for city in preferences.locations + preferences.additional_locations if city.casefold() != "remote india"],
        "remote_india": any(city.casefold() == "remote india" for city in preferences.locations),
        "employment_types": [employment.get(value, value) for value in preferences.employment_types],
        "posted_within_days": preferences.posted_within_days,
        "page_size": preferences.page_size,
        "max_pages": preferences.max_pages,
        "detail_concurrency": preferences.detail_concurrency,
        "detail_refresh_hours": preferences.detail_refresh_hours,
        "seniority": preferences.seniority,
        "work_modes": source.get("work_modes"),
    }
    return IngestionConfig.model_validate({**values, **overrides})


def search_plan(config: IngestionConfig) -> list[SearchFilters]:
    geography = []
    if config.cities:
        aliases = dict.fromkeys(
            alias.title() for city in config.cities
            for alias in CITY_ALIASES.get(normalize_city(city), (city,))
        )
        for mode in dict.fromkeys(config.work_modes or [None]):
            geography.append({"cities": list(aliases), **({"work_mode": mode} if mode else {})})
    if config.remote_india and (config.work_modes is None or "remote" in config.work_modes):
        geography.append({"countries": ["IN"], "work_mode": "remote"})
    roles = list({role.casefold(): role for role in config.roles}.values())
    return [
        SearchFilters(
            query=" OR ".join(f'title:"{role}"' for role in group), posted_within_days=config.posted_within_days,
            limit=config.page_size, seniority=config.seniority, employment_type=config.employment_types, **geo,
        )
        for group in batched(roles, 5) for geo in geography
    ]


def _matches_geography(job: dict[str, Any], query: SearchFilters) -> bool:
    if query.countries:
        return job["work_mode"] == "remote" and "IN" in (job["countries"] or [])
    return (not query.work_mode or job["work_mode"] == query.work_mode) and bool(
        set(job["cities"] or []) & {normalize_city(city) for city in query.cities or []}
    )


async def verify_vacancies(repository: JobRepository, session: SearchSession, slugs: list[str]) -> dict[str, Any]:
    verified = set()
    errors = []
    request_failures = 0
    for batch in batched(dict.fromkeys(slugs), 50):
        try:
            response = await session.check_jobs_open(list(batch))
        except FreehireError as exc:
            errors.append(f"Vacancy check: {exc}")
            request_failures += 1
            if isinstance(exc, FreehireAuthenticationError):
                break
            continue
        rows = response.get("jobs")
        if isinstance(rows, list):
            verified.update(await asyncio.to_thread(repository.update_vacancies, rows, set(batch)))
        missing = set(batch) - verified
        if missing:
            errors.append(f"Vacancy check omitted a usable status for {len(missing)} jobs.")
    return {"verified": len(verified), "unverified": len(set(slugs) - verified),
            "errors": errors, "request_failures": request_failures}


async def execute_ingestion(
    repository: JobRepository, session: SearchSession, config: IngestionConfig, run_id: int,
    *, provider: Provider = "freehire",
) -> dict[str, Any]:
    require_capability(provider, "persistent_ingestion")
    started = perf_counter()
    errors: list[str] = []
    queries: list[dict[str, Any]] = []
    ignored: set[str] = set()
    candidates: dict[str, dict[str, Any]] = {}
    hit_queries: dict[str, list[int]] = defaultdict(list)
    counts = dict(retrieved=0, inserted=0, updated=0, duplicates=0, failed=0, excluded=0,
                  vacancies_verified=0, request_failures=0)
    usable_pages = 0
    status = "failed"
    plan = search_plan(config)
    try:
        await asyncio.to_thread(repository.update_run, run_id, status="running")
        await session.discover()
        await session.get_profile()  # Keep the hosted read-only prerequisite in memory.
        for index, filters in enumerate(plan):
            query_started = perf_counter()
            info = {"parameters": filters.model_dump(exclude_none=True), "pages": 0, "retrieved": 0,
                    "status": "completed", "capped": False, "total": None, "total_is_lower_bound": None,
                    "ignored_params": []}
            queries.append(info)
            offset = 0
            try:
                for page_number in range(1, config.max_pages + 1):
                    page = await session.search_page(filters, offset)
                    rows = page.get("jobs")
                    total = page.get("total")
                    lower = page.get("total_is_lower_bound") is True
                    if page.get("offset") != offset or type(total) is not int or total < 0 or (rows is not None and not isinstance(rows, list)):
                        raise FreehireError("search_jobs returned invalid pagination metadata.")
                    rows = rows or []
                    info.update(pages=page_number, total=total, total_is_lower_bound=lower)
                    counts["retrieved"] += len(rows)
                    info["retrieved"] += len(rows)
                    if page.get("ignored_params"):
                        reported = {item for item in (clean(value) for value in page["ignored_params"]) if item}
                        # Only retain parameter-name-shaped values from the upstream response.
                        names = sorted(name for name in reported if len(name) < 64 and name.replace("_", "").isalnum())
                        info.update(status="degraded", ignored_params=names or ["unknown"])
                        ignored.update(info["ignored_params"])
                        counts["excluded"] += len(rows)
                        break
                    usable_pages += 1
                    for row in rows:
                        slug = clean(row.get("slug")) if isinstance(row, dict) else None
                        if not slug or len(slug) > 512:
                            counts["failed"] += 1
                            continue
                        try:
                            require_job_persistence(row)
                        except RestrictedPersistence as exc:
                            counts["failed"] += 1
                            if exc.message not in errors:
                                errors.append(exc.message)
                            continue
                        preview = normalize_job(row, extra_cities=config.cities)
                        if not _matches_geography(preview, filters):
                            counts["excluded"] += 1
                            continue
                        if slug in candidates:
                            counts["duplicates"] += 1
                        candidates.setdefault(slug, row)
                        if not hit_queries[slug] or hit_queries[slug][-1] != index:
                            hit_queries[slug].append(index)
                    offset += len(rows)
                    if not rows or (not lower and offset >= total) or (len(rows) < config.page_size and lower):
                        break
                    if len(rows) < config.page_size:
                        info["status"] = "partial"
                        errors.append(f"Query {index + 1} ended before its reported total.")
                        break
                    if page_number == config.max_pages:
                        info["capped"] = True
            except FreehireError as exc:
                info["status"] = "partial" if info["pages"] else "failed"
                counts["request_failures"] += 1
                errors.append(f"Query {index + 1}: {exc}")
                if isinstance(exc, FreehireAuthenticationError):
                    break
            finally:
                info["duration_seconds"] = round(perf_counter() - query_started, 3)

        existing = await asyncio.to_thread(repository.existing, list(candidates))
        cutoff = timestamp(datetime.now(timezone.utc) - timedelta(hours=config.detail_refresh_hours))
        saved = []
        failed_details = 0
        for batch in batched(candidates, 25):
            refresh = []
            for slug in batch:
                previous = existing.get(slug)
                posted = timestamp(candidates[slug].get("posted_at"))
                if (not previous or not previous["description"] or not previous["details_fetched_at"]
                        or previous["details_fetched_at"] <= cutoff or (posted and posted != previous["posted_at"])):
                    refresh.append(slug)
            details = await asyncio.gather(*(session.get_job(slug) for slug in refresh), return_exceptions=True)
            by_slug = dict(zip(refresh, details, strict=True))
            for slug in batch:
                payload = candidates[slug]
                detail = by_slug.get(slug)
                if isinstance(detail, Job) and detail.data.get("slug", slug) != slug:
                    detail = FreehireError("get_job returned a different slug.")
                if isinstance(detail, FreehireError):
                    counts["failed"] += 1
                    counts["request_failures"] += 1
                    failed_details += 1
                elif isinstance(detail, BaseException):
                    raise detail
                elif isinstance(detail, Job):
                    try:
                        require_job_persistence(detail.data)
                    except RestrictedPersistence as exc:
                        counts["failed"] += 1
                        if exc.message not in errors:
                            errors.append(exc.message)
                        continue
                    payload = {**payload, **{key: value for key, value in detail.data.items() if value is not None}}
                normalized = normalize_job(payload, extra_cities=config.cities)
                try:
                    _, inserted = await asyncio.to_thread(
                        repository.save_discovery, run_id, slug, normalized, hit_queries[slug], detail=isinstance(detail, Job),
                    )
                except RestrictedPersistence as exc:
                    counts["failed"] += 1
                    if exc.message not in errors:
                        errors.append(exc.message)
                    continue
                except IntegrityError:
                    counts["failed"] += 1
                    if "A job record failed database integrity validation." not in errors:
                        errors.append("A job record failed database integrity validation.")
                    continue
                saved.append(slug)
                counts["inserted" if inserted else "updated"] += 1
                if not inserted:
                    counts["duplicates"] += 1
        if failed_details:
            errors.append(f"Full detail unavailable for {failed_details} jobs. Their search previews were retained.")
        verification = await verify_vacancies(repository, session, saved)
        counts["vacancies_verified"] = verification["verified"]
        counts["request_failures"] += verification["request_failures"]
        errors.extend(verification["errors"])
        if ignored:
            status = "degraded"
        elif errors or counts["failed"]:
            status = "partial" if usable_pages else "failed"
        else:
            status = "completed"
    except FreehireError as exc:
        counts["request_failures"] += 1
        errors.append(str(exc))
    except asyncio.CancelledError:
        status = "interrupted"
        errors.append("Ingestion was interrupted.")
        raise
    except Exception as exc:
        status = "partial" if counts["inserted"] or counts["updated"] else "failed"
        errors.append(f"Internal ingestion error ({type(exc).__name__}).")
        raise
    finally:
        single_query = queries[0] if len(queries) == 1 and len(plan) == 1 else {}
        await asyncio.to_thread(
            repository.update_run, run_id, **counts, status=status, completed_at=now_utc(),
            duration_seconds=round(perf_counter() - started, 3), api_requests=session.requests,
            queries=queries, ignored_params=sorted(ignored), total_reported=single_query.get("total"),
            total_is_lower_bound=single_query.get("total_is_lower_bound"),
            error_summary=" ".join(errors)[:2000] or None, capped=any(query["capped"] for query in queries),
        )
    return await asyncio.to_thread(repository.run, run_id)
