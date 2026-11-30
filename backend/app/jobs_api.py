"""Local read API and background ingestion entry point."""
from __future__ import annotations

import asyncio
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from .candidate_store import stored_search_preferences
from .config import PROJECT_ROOT, get_settings
from .database import IngestionBusy, database_engine, ingestion_lock, migrate
from .ingestion import configured_ingestion, execute_ingestion
from .job_repository import JobRepository
from .mcp.freehire_search import SearchSession, make_client

router = APIRouter(prefix="/api")
DATABASE_PATH = PROJECT_ROOT / "data" / "database" / "jobpilot.db"
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0)]


@lru_cache
def get_repository() -> JobRepository:
    engine = database_engine(DATABASE_PATH)
    migrate(engine)
    return JobRepository(engine)


Repository = Annotated[JobRepository, Depends(get_repository)]


class JobFilters(BaseModel):
    limit: int = Field(30, ge=1, le=100)
    offset: int = Field(0, ge=0)
    title: str | None = Field(None, min_length=1, max_length=150)
    company: str | None = Field(None, min_length=1, max_length=150)
    location: str | None = Field(None, min_length=1, max_length=150)
    work_mode: Literal["remote", "hybrid", "onsite"] | None = None
    employment_type: Literal["full_time", "internship", "contract", "part_time"] | None = None
    seniority: str | None = Field(None, min_length=1, max_length=50)
    posted_since: AwareDatetime | None = None
    posted_before: AwareDatetime | None = None
    vacancy_status: Literal["open", "closed", "not_found"] | None = None
    catalog_source: str | None = Field(None, min_length=1, max_length=100)
    reality: str | None = Field(None, min_length=1, max_length=100)
    fake_freshness: bool | None = None
    ghost_level: str | None = Field(None, min_length=1, max_length=100)


@router.post("/jobs/ingest", status_code=status.HTTP_202_ACCEPTED)
async def ingest(
    repository: Repository, background: BackgroundTasks,
    overrides: Annotated[dict | None, Body()] = None,
) -> dict:
    try:
        shared = await asyncio.to_thread(stored_search_preferences, repository.engine)
        config = configured_ingestion(shared, **(overrides or {}))
    except (ValidationError, ValueError, OSError) as exc:
        problems = [{"field": ".".join(map(str, error["loc"])), "type": error["type"]}
                    for error in exc.errors()] if isinstance(exc, ValidationError) else None
        raise HTTPException(422, {"message": "Invalid ingestion configuration.", "fields": problems}) from None
    lock = ingestion_lock(Path(repository.engine.url.database))
    try:
        lock.__enter__()
    except IngestionBusy as exc:
        raise HTTPException(409, str(exc)) from None
    try:
        run_id = await asyncio.to_thread(repository.start_run, config.model_dump(), "queued")
    except BaseException:
        lock.__exit__(None, None, None)
        raise

    async def run() -> None:
        try:
            session = SearchSession(make_client(get_settings()), config.detail_concurrency)
            await execute_ingestion(repository, session, config, run_id)
        except Exception:
            current = await asyncio.to_thread(repository.run, run_id)
            if current and current["status"] == "queued":
                await asyncio.to_thread(repository.update_run, run_id, status="failed", error_summary="Could not start ingestion.")
        finally:
            lock.__exit__(None, None, None)

    background.add_task(run)
    return {"run_id": run_id, "status": "queued", "status_url": f"/api/search-runs/{run_id}"}


@router.get("/jobs")
def get_jobs(repository: Repository, filters: Annotated[JobFilters, Query()]) -> dict:
    return repository.job_list(**filters.model_dump())


@router.get("/jobs/stats")
def get_statistics(repository: Repository) -> dict:
    return repository.stats()


@router.get("/jobs/{job_id}")
def get_job(repository: Repository, job_id: int) -> dict:
    result = repository.job(job_id)
    if result is None:
        raise HTTPException(404, "Job not found.")
    return result


@router.get("/companies")
def get_companies(repository: Repository, limit: PageLimit = 30, offset: PageOffset = 0) -> dict:
    return repository.company_list(limit, offset)


@router.get("/search-runs")
def get_runs(repository: Repository, limit: PageLimit = 30, offset: PageOffset = 0) -> dict:
    return repository.run_list(limit, offset)


@router.get("/search-runs/{run_id}")
def get_run(repository: Repository, run_id: int) -> dict:
    result = repository.run(run_id)
    if result is None:
        raise HTTPException(404, "Search run not found.")
    return result
