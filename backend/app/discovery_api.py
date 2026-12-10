"""Loopback-only manual discovery endpoints with no caching or history."""
import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from .candidate_api import PrivateRoute, Store
from .discovery import Detail, Search, job_summary, local_assessment, service
from .discovery_policy import DiscoveryError

class DiscoveryRoute(PrivateRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def no_store(request):
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse({"detail": {"code": "invalid_input"}}, status_code=422,
                                    headers={"Cache-Control": "no-store"})
            except HTTPException as exc:
                raise HTTPException(exc.status_code, exc.detail,
                                    headers={**(exc.headers or {}), "Cache-Control": "no-store"}) from None
            except Exception:
                raise HTTPException(500, {"code": "discovery_failed"},
                                    headers={"Cache-Control": "no-store"}) from None

        return no_store


router = APIRouter(prefix="/api/discovery", route_class=DiscoveryRoute)


@router.get("/agents")
async def agents() -> list[dict]:
    return service.status()


@router.post("/search")
async def search(request: Request, payload: Search) -> dict:
    async def wait_for_disconnect() -> None:
        # FastAPI has parsed the POST body before calling this endpoint. This is
        # the only reader of the request receive channel until the handler exits.
        while (await request.receive())["type"] != "http.disconnect":
            pass

    operation = asyncio.create_task(service.search(payload), name="discovery-search")
    disconnect = asyncio.create_task(wait_for_disconnect(), name="discovery-disconnect")
    try:
        done, _ = await asyncio.wait((operation, disconnect), return_when=asyncio.FIRST_COMPLETED)
        if operation in done:
            return operation.result()
        disconnect.result()
        raise HTTPException(499, {"code": "client_disconnected"})
    finally:
        for task in (operation, disconnect):
            if not task.done():
                task.cancel()
        await asyncio.gather(operation, disconnect, return_exceptions=True)


@router.post("/details")
async def details(request: Detail, store: Store) -> dict:
    try:
        row = await service.details(request)
    except DiscoveryError as exc:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        status = {"timeout": 504, "provider_busy": 409, "rate_limited": 429, "client_pacing": 429,
                  "provider_policy_denied": 403}.get(exc.code, 502)
        raise HTTPException(status, {"code": exc.code, "retry_after": exc.retry_after}, headers=headers) from None
    job = job_summary(request.provider, request.job_id, row)
    description = row.get("description")
    assessment, assessment_error = None, None
    try:
        assessment = await run_in_threadpool(local_assessment, request.provider, row, store)
    except Exception:
        assessment_error = "local_assessment_failed"
    return {"job": job, "description": description if isinstance(description, str) else None,
            "assessment": assessment, "assessment_error": assessment_error}
