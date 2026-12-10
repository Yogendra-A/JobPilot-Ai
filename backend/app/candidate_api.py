"""Loopback-only endpoints for resume metadata, parsing and candidate review."""
from __future__ import annotations

import asyncio
import json
from ipaddress import ip_address
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.routing import APIRoute
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from .candidate_models import ResumeMetadata, ResumePatch
from .candidate_store import CandidateError, CandidateStore
from .config import PROJECT_ROOT
from .discovery_policy import RestrictedPersistence
from .jobs_api import Repository
from .resume_parser import MAX_BYTES


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def local_handler(request: Request):
            try:
                local_client = bool(request.client and ip_address(request.client.host).is_loopback)
            except ValueError:
                local_client = False
            origin = request.headers.get("origin")
            if (not local_client or request.url.hostname not in {"localhost", "127.0.0.1", "::1"}
                    or (origin and origin != str(request.base_url).rstrip("/"))
                    or request.headers.get("sec-fetch-site") == "cross-site"):
                response = JSONResponse({"detail": {"code": "local_access_only"}}, status_code=403)
            else:
                try:
                    response = await handler(request)
                except RestrictedPersistence as exc:
                    response = JSONResponse({"detail": {"code": exc.code, "message": exc.message}}, status_code=422)
                except CandidateError as exc:
                    detail = {"code": exc.code}
                    if exc.resume_id is not None:
                        detail["resume_id"] = exc.resume_id
                    response = JSONResponse({"detail": detail}, status_code=exc.status)
                except ValidationError as exc:
                    response = JSONResponse({"detail": {"code": "invalid_input", "fields": [
                        {"path": ".".join(map(str, error["loc"])), "type": error["type"]}
                        for error in exc.errors(include_input=False)
                    ]}}, status_code=422)
            response.headers["Cache-Control"] = "no-store"
            return response

        return local_handler


router = APIRouter(prefix="/api", route_class=PrivateRoute)


def get_candidate_store(repository: Repository) -> CandidateStore:
    return CandidateStore(repository.engine, PROJECT_ROOT / "data" / "resumes", PROJECT_ROOT / "cache" / "temp")


Store = Annotated[CandidateStore, Depends(get_candidate_store)]


@router.post("/resumes/upload", status_code=201, openapi_extra={
    "requestBody": {"required": True, "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}},
    "parameters": [{"name": "X-Resume-Metadata", "in": "header", "required": False,
                    "schema": {"type": "string"}, "description": "Resume metadata encoded as a JSON object."}],
})
async def upload_resume(request: Request, store: Store) -> dict:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/pdf":
        raise CandidateError("expected_application_pdf", 415)
    try:
        header = json.loads(request.headers.get("x-resume-metadata", "{}"))
        if not isinstance(header, dict):
            raise ValueError
        size = int(request.headers.get("content-length", "0"))
        if size < 0:
            raise ValueError
    except ValueError:
        raise CandidateError("invalid_upload_headers", 400) from None
    if size > MAX_BYTES:
        raise CandidateError("file_too_large", 413)
    filename = header.pop("filename", "resume.pdf")
    reuse = header.pop("reuse", False)
    if not isinstance(filename, str) or type(reuse) is not bool:
        raise CandidateError("invalid_upload_headers", 400)
    metadata = ResumeMetadata.model_validate({"name": "Resume", **header})
    data = bytearray()
    try:
        async with asyncio.timeout(30):
            async for chunk in request.stream():
                if len(data) + len(chunk) > MAX_BYTES:
                    raise CandidateError("file_too_large", 413)
                data.extend(chunk)
    except TimeoutError:
        raise CandidateError("upload_timeout", 408) from None
    return await run_in_threadpool(store.upload, bytes(data), filename, metadata, reuse=reuse)


@router.get("/resumes")
def list_resumes(store: Store, limit: Annotated[int, Query(ge=1, le=100)] = 50,
                 offset: Annotated[int, Query(ge=0)] = 0) -> dict:
    return store.list_resumes(limit, offset)


@router.get("/resumes/{resume_id}")
def get_resume(resume_id: int, store: Store) -> dict:
    return store.resume(resume_id)


@router.patch("/resumes/{resume_id}")
def update_resume(resume_id: int, patch: ResumePatch, store: Store) -> dict:
    return store.patch_resume(resume_id, patch)


@router.post("/resumes/{resume_id}/parse")
def parse_resume(resume_id: int, store: Store) -> dict:
    return store.parse(resume_id)


@router.get("/resumes/{resume_id}/parsed")
def get_parsed(resume_id: int, store: Store) -> dict:
    return store.parsed(resume_id)


@router.delete("/resumes/{resume_id}")
def delete_resume(resume_id: int, store: Store) -> dict:
    return store.delete_resume(resume_id)


@router.get("/profile")
def get_profile(store: Store) -> dict:
    return store.profile()


@router.patch("/profile")
def patch_profile(store: Store, payload: Annotated[dict, Body()]) -> dict:
    values = dict(payload)
    ids = values.pop("confirm_evidence_ids", [])
    if not isinstance(ids, list):
        raise CandidateError("invalid_evidence_selection")
    return store.patch_profile(values, ids)


def profile_section(store: CandidateStore, group: str) -> dict:
    return {"items": store.profile()["profile"][group], "suggestions": store.review(group)}


@router.get("/profile/skills")
def get_skills(store: Store) -> dict:
    return profile_section(store, "skills")


@router.get("/profile/experience")
def get_experience(store: Store) -> dict:
    return profile_section(store, "experience")


@router.get("/profile/projects")
def get_projects(store: Store) -> dict:
    return profile_section(store, "projects")


@router.get("/profile/education")
def get_education(store: Store) -> dict:
    return profile_section(store, "education")


@router.get("/profile/conflicts")
def get_conflicts(store: Store) -> dict:
    return {"items": store.conflicts()}


@router.get("/profile/preferences")
def get_preferences(store: Store) -> dict:
    return store.preferences()


@router.patch("/profile/preferences")
def update_preferences(store: Store, payload: Annotated[dict, Body()]) -> dict:
    return store.patch_preferences(payload)
