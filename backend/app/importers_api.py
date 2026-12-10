"""Loopback-only Smart Job Source Importer API endpoints."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, BackgroundTasks, File, UploadFile

from .candidate_api import PrivateRoute
from .candidate_store import CandidateStore
from .config import PROJECT_ROOT
from .importers.service import (
    CommitImportRequest,
    DiscoveryRequest,
    SourceImporterService,
    TrackDiscoveredRequest,
    WatchlistUpdate,
)
from .jobs_api import get_repository

router = APIRouter(prefix="/api/sources", route_class=PrivateRoute)

_background_tasks: set[asyncio.Task] = set()


def get_importer_service() -> SourceImporterService:
    repo = get_repository()
    return SourceImporterService(
        repo.engine,
        CandidateStore(repo.engine, PROJECT_ROOT / "data" / "resumes", PROJECT_ROOT / "cache" / "temp"),
    )


@router.post("/preview")
async def preview_source(file: UploadFile = File(...)):
    content = await file.read()
    service = get_importer_service()
    return service.preview_upload(file.filename or "upload.csv", content).model_dump()


@router.post("/import")
def commit_source_import(request: CommitImportRequest):
    return get_importer_service().commit_import(request)


@router.get("/history")
def source_import_history():
    return get_importer_service().list_history()


@router.get("/watchlist")
def list_watchlist():
    return get_importer_service().list_watchlist()


@router.patch("/watchlist/{watchlist_id}")
def update_watchlist_item(watchlist_id: int, patch: WatchlistUpdate):
    return get_importer_service().update_watchlist(watchlist_id, patch)


@router.delete("/watchlist/{watchlist_id}")
def delete_watchlist_item(watchlist_id: int):
    return get_importer_service().delete_watchlist(watchlist_id)


@router.post("/discover")
async def start_source_discovery(request: DiscoveryRequest, background_tasks: BackgroundTasks):
    service = get_importer_service()
    run_id, targets = service.create_discovery_run(request)
    task = asyncio.create_task(service.execute_discovery_run(run_id, targets, request))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return service.get_run(run_id)


@router.get("/discover/{run_id}")
def get_source_discovery_run(run_id: int):
    return get_importer_service().get_run(run_id)


@router.post("/track")
def track_discovered_job(request: TrackDiscoveredRequest):
    return get_importer_service().save_to_tracker(request)
