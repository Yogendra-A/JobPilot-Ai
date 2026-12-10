from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from backend.app.config import PROJECT_ROOT
from backend.app.database import IngestionBusy, database_engine, ingestion_lock, migrate
from backend.app.ingestion import IngestionConfig, execute_ingestion, search_plan, verify_vacancies
from backend.app.job_normalization import normalize_job, timestamp
from backend.app.job_repository import JobRepository
from backend.app.jobs_api import get_repository
from backend.app.main import app
from backend.app.mcp.freehire_client import FreehireUnavailableError
from backend.app.mcp.freehire_search import Job


@pytest.fixture
def catalog():
    cache = PROJECT_ROOT / "cache" / "temp"
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache) as directory:
        path = Path(directory) / "isolated.db"
        engine = database_engine(path)
        migrate(engine)
        yield JobRepository(engine), path
        engine.dispose()


def sample(slug="a", **data):
    return {
        "slug": slug, "title": " Python   Developer ", "company": " Example Company ",
        "company_slug": "example", "source": "board-one", "location": " Bangalore, India ",
        "countries": ["in"], "work_mode": "hybrid", "employment_type": "full_time", "seniority": "junior",
        "posted_at": "2026-11-27T07:30:00+05:30", "first_seen_at": "2026-11-27T08:00:00+05:30",
        "salary_min": 20000, "salary_max": 26000, "salary_currency": "inr", "salary_period": "month",
        "apply_url": "https://www.example.org/jobs/123?utm_source=board",
        **data,
    }


def test_migration_company_duplicate_history_and_restart(catalog):
    repo, path = catalog
    revision = repo.engine.connect()
    try:
        assert revision.scalar(text("select version_num from alembic_version")) == "0008"
        assert revision.scalar(text("PRAGMA foreign_keys")) == 1
    finally:
        revision.close()
    assert set(inspect(repo.engine).get_table_names()) >= {"search_runs", "job_discoveries", "duplicate_candidates"}
    migrate(repo.engine)
    first = repo.start_run({})
    job_id, inserted = repo.save_discovery(first, "a", normalize_job(sample()), [0], detail=False)
    assert inserted
    repo.update_run(first, status="completed")
    second = repo.start_run({})
    same_id, inserted = repo.save_discovery(
        second, "a", normalize_job(sample(company="Real Name")), [0, 1], detail=False,
    )
    assert (same_id, inserted) == (job_id, False)
    flagged_id, _ = repo.save_discovery(second, "b", normalize_job(sample(
        "b", company="Real Name", source="board-two", apply_url="http://example.org/jobs/123",
    )), [1], detail=False)
    unrelated_id, _ = repo.save_discovery(second, "c", normalize_job(sample(
        "c", company="Real Name", apply_url="https://example.org/jobs/124",
    )), [1], detail=False)
    engine = database_engine(path)
    try:
        persistent = JobRepository(engine)
        assert persistent.stats()["jobs"] == 3
        assert persistent.stats()["companies"] == 1
        assert persistent.job(job_id)["discovery_run_ids"] == [first, second]
        assert persistent.job(job_id)["duplicate_candidates"][0]["other_job_id"] == flagged_id
        assert not persistent.job(unrelated_id)["duplicate_candidates"]
        assert persistent.company_list(10, 0)["items"][0]["name"] == "Real Name"
    finally:
        engine.dispose()


def test_normalization_uses_observed_values():
    normalized = normalize_job(sample(
        work_mode="On-site", salary_period="monthly", skills=["Python", "python ", None],
        requirements=[{"priority": "required", "text": " Python "}, {"priority": "preferred", "text": "Git"}],
        description="Line one\nLine two", closed_at="invalid", fake_freshness=False,
    ))
    assert normalized["cities"] == ["bengaluru"]
    assert normalized["original_location"] == "Bangalore, India"
    assert normalized["work_mode"] == "onsite"
    assert normalized["countries"] == ["IN"]
    assert normalized["salary_min"] == 20000
    assert normalized["salary_period"] == "month"
    assert normalized["salary_currency"] == "INR"
    assert normalized["skills"] == ["python"]
    assert normalized["mandatory_requirements"] == ["Python"]
    assert normalized["preferred_requirements"] == ["Git"]
    assert normalized["description"] == "Line one\nLine two"
    assert normalized["posted_at"] == "2026-11-27T02:00:00.000000Z"
    assert normalized["closed_at"] is None and timestamp("2026-11-27") is None
    assert normalized["fake_freshness"] is False
    assert normalized["review_flags"] == ["test_like_company_name"]
    invalid = normalize_job({"salary_min": "20", "salary_max": True, "salary_currency": "?", "location": ["India"],
                             "company": {}, "work_mode": "teleport", "apply_url": "javascript:test"})
    for key in ("salary_min", "salary_max", "salary_currency", "cities", "work_mode", "company_name", "application_url"):
        assert invalid[key] is None


class MockSearch:
    def __init__(self, *, fail_detail=False):
        self.requests = 0
        self.search_calls = []
        self.details = []
        self.vacancy_calls = []
        self.fail_detail = fail_detail

    async def discover(self):
        self.requests += 1

    async def get_profile(self):
        self.requests += 1

    async def search_page(self, filters, offset):
        self.requests += 1
        self.search_calls.append((filters, offset))
        if filters.countries:
            return {"jobs": [sample("rejected", location="Worldwide", countries=["US"], work_mode="remote")],
                    "total": 1, "offset": offset}
        return {"jobs": [sample(), sample(), {"slug": ""}], "total": 10, "offset": offset, "total_is_lower_bound": True}

    async def get_job(self, slug):
        self.requests += 1
        self.details.append(slug)
        if self.fail_detail:
            raise FreehireUnavailableError("Fixture detail timed out.")
        return Job(slug, "freehire_mcp", sample(slug, description="Complete job description.", reality="fresh"))

    async def check_jobs_open(self, slugs):
        self.requests += 1
        self.vacancy_calls.append(slugs)
        return {"jobs": [{"slug": slug, "status": "open", "last_seen_at": "2026-11-27T10:00:00Z"} for slug in slugs]}


@pytest.mark.asyncio
async def test_partial_ingestion_cached_refreshes_and_capped_totals(catalog):
    repo, _ = catalog
    config = IngestionConfig(roles=["AI Engineer"], page_size=3)
    session = MockSearch(fail_detail=True)
    first = repo.start_run(config.model_dump())
    run = await execute_ingestion(repo, session, config, first)
    assert (run["status"], run["inserted"], run["duplicates"], run["failed"], run["excluded"]) == ("partial", 1, 1, 2, 1)
    assert run["capped"] and run["total_reported"] is None
    assert run["queries"][0]["total_is_lower_bound"] and run["queries"][0]["total"] == 10
    assert run["request_failures"] == 1
    assert run["vacancies_verified"] == 1
    assert len(session.search_calls) == 2
    session = MockSearch()
    for expected in (["a"], []):
        run_id = repo.start_run(config.model_dump())
        run = await execute_ingestion(repo, session, config, run_id)
        assert run["updated"] == 1 and run["inserted"] == 0 and run["duplicates"] == 2
        assert session.details == expected
        session.details.clear()
    assert repo.stats()["job_discoveries"] == 3
    assert repo.job(1)["description"] == "Complete job description."


@pytest.mark.asyncio
async def test_ingestion_rejects_encoded_provenance_before_normalizing_search_and_details(catalog):
    repo, path = catalog
    url = "https://%68iringant.ai/jobs/fixture"
    marker = "SYNTHETIC_RESTRICTED_INGESTION_11I"

    class Search(MockSearch):
        async def search_page(self, filters, offset):
            return {"jobs": [sample("search-denied", source_url=url, description=marker),
                             sample("detail-denied"), sample("allowed")], "total": 3, "offset": offset}

        async def get_job(self, slug):
            if slug == "detail-denied":
                return Job(slug, "freehire_mcp", sample(slug, provider_metadata={"listing_url": url}, description=marker))
            assert slug == "allowed"
            return await super().get_job(slug)

    config = IngestionConfig(roles=["AI Engineer"], page_size=3, remote_india=False)
    run = await execute_ingestion(repo, Search(), config, repo.start_run(config.model_dump()))
    assert (run["inserted"], run["failed"]) == (1, 2)
    assert set(repo.existing(["allowed", "search-denied", "detail-denied"])) == {"allowed"}
    assert marker.encode() not in path.read_bytes()


@pytest.mark.asyncio
async def test_ignored_parameters_and_offset_progress(catalog):
    repo, _ = catalog

    class Pages(MockSearch):
        async def search_page(self, filters, offset):
            self.search_calls.append(offset)
            return {"jobs": [sample()], "total": 3, "offset": offset,
                    "ignored_params": ["cities"] if offset == 1 else []}

    config = IngestionConfig(roles=["AI Engineer"], page_size=1, max_pages=3, remote_india=False)
    session = Pages()
    run = await execute_ingestion(repo, session, config, repo.start_run(config.model_dump()))
    assert run["status"] == "degraded"
    assert run["ignored_params"] == ["cities"]
    assert session.search_calls == [0, 1]
    assert run["total_reported"] == 3 and run["retrieved"] == 2 and run["excluded"] == 1


@pytest.mark.asyncio
async def test_vacancy_batches_closed_and_reopened(catalog):
    repo, _ = catalog
    run = repo.start_run({})
    slugs = [str(n) for n in range(51)]
    for slug in slugs:
        repo.save_discovery(run, slug, normalize_job(sample(slug, closed_at="2026-11-28T00:00:00Z")), [0], detail=False)
    session = MockSearch()
    result = await verify_vacancies(repo, session, slugs)
    assert [len(batch) for batch in session.vacancy_calls] == [50, 1]
    assert result["verified"] == 51
    first = repo.job(1)
    assert first["vacancy_status"] == "open" and first["closed_at"] is None
    assert first["vacancy_verified_at"] is not None


def test_api_filters_pagination_and_concurrent_lock(catalog, monkeypatch):
    repo, path = catalog
    run = repo.start_run({})
    repo.save_discovery(run, "a", normalize_job(sample(fake_freshness=True, reality="stale")), [0], detail=False)
    repo.save_discovery(run, "b", normalize_job(sample("b", title="AI Engineer", work_mode="onsite")), [1], detail=False)
    repo.update_run(run, status="completed")
    monkeypatch.setitem(app.dependency_overrides, get_repository, lambda: repo)
    with TestClient(app) as client:
        response = client.get("/api/jobs", params={
            "title": "python", "company": "example", "location": "Bangalore", "work_mode": "hybrid",
            "employment_type": "full_time", "seniority": "junior", "fake_freshness": "true", "reality": "stale",
            "catalog_source": "board-one", "posted_since": "2026-11-26T00:00:00Z", "limit": 1,
        })
        assert response.status_code == 200
        assert response.json()["total"] == 1 and response.json()["items"][0]["freehire_slug"] == "a"
        assert client.get("/api/jobs?limit=1&offset=1").json()["total"] == 2
        assert client.get("/api/jobs/1").json()["discovery_run_ids"] == [run]
        assert client.get("/api/jobs/stats").json()["jobs"] == 2
        assert client.get("/api/companies").json()["total"] == 1
        assert client.get("/api/search-runs").json()["total"] == 1
        assert client.get(f"/api/search-runs/{run}").json()["status"] == "completed"
        with ingestion_lock(path):
            assert client.post("/api/jobs/ingest", json={"roles": ["AI Engineer"]}).status_code == 409
            with pytest.raises(IngestionBusy):
                with ingestion_lock(path):
                    pass


def test_plan_groups_at_most_five_titles_and_separates_geography():
    plan = search_plan(IngestionConfig())
    assert len(plan) == 6
    assert all(filters.query.count(" OR ") <= 4 for filters in plan)
    assert all(filters.cities is None or filters.countries is None for filters in plan)
    assert plan[0].cities[:2] == ["Bengaluru", "Bangalore"]


def test_api_submission_persists_completed_run(catalog, monkeypatch):
    from backend.app import jobs_api

    repo, _ = catalog
    monkeypatch.setitem(app.dependency_overrides, get_repository, lambda: repo)
    monkeypatch.setattr(jobs_api, "make_client", lambda settings: None)
    monkeypatch.setattr(jobs_api, "SearchSession", lambda client, concurrency: MockSearch())
    with TestClient(app) as client:
        response = client.post("/api/jobs/ingest", json={
            "roles": ["AI Engineer"], "remote_india": False, "page_size": 3,
        })
        assert response.status_code == 202
        run = client.get(response.json()["status_url"]).json()
        assert run["status"] == "partial"
        assert run["inserted"] == 1 and run["vacancies_verified"] == 1
        assert client.post("/api/jobs/ingest", json={"cities": [], "remote_india": False}).status_code == 422


def test_duplicate_content_evidence_has_stable_identity(catalog):
    repo, _ = catalog
    description = "Implement trustworthy services and deploy them. " * 5
    run = repo.start_run({})
    left, _ = repo.save_discovery(run, "a", normalize_job(sample(
        description=description, apply_url="https://example.org/jobs/left",
    )), [0], detail=True)
    right, _ = repo.save_discovery(run, "b", normalize_job(sample(
        "b", description=description.upper(), location="Bengaluru, India",
        apply_url="https://example.org/jobs/right", source="board-two",
    )), [0], detail=True)
    pair = repo.job(left)["duplicate_candidates"][0]
    assert pair["other_job_id"] == right and pair["reason"] == "company_title_location_description"
    repo.update_run(run, status="completed")
    run = repo.start_run({})
    repo.save_discovery(run, "a", normalize_job(sample()), [0], detail=False)
    assert repo.job(left)["duplicate_candidates"] == [pair]

