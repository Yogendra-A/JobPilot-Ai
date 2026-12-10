from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse
from starlette.responses import FileResponse
from starlette.staticfiles import StaticFiles
from fastapi import HTTPException

from .config import get_settings
from .jobs_api import router
from .candidate_api import router as candidate_router
from .matching_api import router as matching_router
from .dashboard_api import router as dashboard_router
from .config import PROJECT_ROOT
from .mcp.freehire_search import make_client

from .application_api import router as application_router

from .tracker_api import router as tracker_router
from .research_api import router as research_router

from .automation_api import router as automation_router, lifespan
from .discovery_api import router as discovery_router
from .importers_api import router as importers_router

app = FastAPI(title="JobPilot AI", lifespan=lifespan)
app.include_router(router)
app.include_router(candidate_router)
app.include_router(matching_router)
app.include_router(dashboard_router)
app.include_router(application_router)
app.include_router(tracker_router)
app.include_router(research_router)
app.include_router(automation_router)
app.include_router(discovery_router)
app.include_router(importers_router)


@app.middleware("http")
async def guard_browser_writes(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"} and request.url.path.startswith("/api/"):
        origin = request.headers.get("origin")
        if (origin is not None and (origin != str(request.base_url).rstrip("/")
                                   or request.url.hostname not in {"localhost", "127.0.0.1", "::1"})) or (
            request.headers.get("sec-fetch-site") == "cross-site"
        ):
            return JSONResponse({"detail": {"code": "local_access_only"}}, 403, headers={"Cache-Control": "no-store"})
    return await call_next(request)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "healthy"}


@app.get("/api/integrations/freehire/status")
async def freehire_status() -> dict[str, object]:
    settings = get_settings()
    status = await make_client(settings).status()
    return {"integration": "freehire", "status": status.state, "detail": status.detail, "tool_count": status.tool_count}



@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if request.url.path.startswith(("/api/resumes", "/api/profile", "/api/matches", "/api/recommendations", "/api/match-runs", "/api/dashboard", "/api/application-drafts", "/api/applications", "/api/research", "/api/automation", "/api/notifications", "/api/sources")) or request.url.path.endswith(("/application-readiness", "/resume-suggestions")):
        return JSONResponse({"detail": {"code": "invalid_input", "fields": [
            {"path": ".".join(map(str, item["loc"])), "type": item["type"]} for item in error.errors()
        ]}}, status_code=422, headers={"Cache-Control": "no-store"})
    return await request_validation_exception_handler(request, error)


dist = PROJECT_ROOT / "frontend" / "dist"
if (dist / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="dashboard-assets")


@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str):
    if path and path.split("/", 1)[0] not in {"jobs", "recommendations", "review", "skipped", "resumes", "profile", "history", "settings", "applications", "tracker", "research", "automation", "notifications", "discovery", "sources"}:
        raise HTTPException(404, "Not found.")
    if not (dist / "index.html").is_file():
        raise HTTPException(404, "Build the JobPilot dashboard or use the Vite development server.")
    return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

