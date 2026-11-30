"""Serve a fictional, isolated tracker catalog for local browser acceptance."""
import argparse
from pathlib import Path

import uvicorn
from sqlalchemy import select

from backend.app.candidate_api import get_candidate_store
from backend.app.candidate_store import CandidateStore
from backend.app.config import PROJECT_ROOT
from backend.app.database import database_engine, migrate
from backend.app.job_normalization import normalize_job
from backend.app.job_repository import JobRepository
from backend.app.jobs_api import get_repository
from backend.app.main import app
from backend.app.schema_v1 import jobs
from backend.tests.test_tracker import seed_materials


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, help="New local run name, or the same name to verify persistence.")
    parser.add_argument("--port", type=int, default=8007)
    args = parser.parse_args()
    if not args.run.isascii() or not args.run.isalnum() or len(args.run) > 32:
        parser.error("Run names must be ASCII letters and digits, up to 32 characters.")
    expected = PROJECT_ROOT.resolve() / "cache" / "temp" / "tracker-smoke" / args.run
    if expected.resolve() != expected:
        parser.error("The isolated database folder must remain inside cache/temp/tracker-smoke.")
    engine = database_engine(expected / "isolation.db")
    migrate(engine)
    repository = JobRepository(engine)
    candidate = CandidateStore(engine, expected / "resumes", expected / "temp")
    with engine.connect() as db:
        seeded = bool(db.scalar(select(jobs.c.id).limit(1)))
    if not seeded:
        candidate.patch_profile({"skills": [{"original_name": "Python", "verification": "confirmed"}]})
        run = repository.start_run({})
        repository.save_discovery(run, "tracker-fictional", normalize_job({
            "title": "Fictional Catalog Engineer", "company": "Fictional Catalog Labs", "company_slug": "fictional-catalog",
            "description": "Python required.", "location": "Bengaluru", "application_url": "https://example.invalid/job/1",
        }), [0], detail=True)
        seed_materials(candidate)
    app.dependency_overrides[get_repository] = lambda: repository
    app.dependency_overrides[get_candidate_store] = lambda: candidate

    async def isolated(scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/api/integrations/freehire/status":
            from starlette.responses import JSONResponse
            response = JSONResponse({"status": "unavailable", "detail": "Isolated verification", "tool_count": 0})
            await response(scope, receive, send)
            return
        await app(scope, receive, send)

    uvicorn.run(isolated, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
