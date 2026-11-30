from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text, update

from backend.app.candidate_api import get_candidate_store
from backend.app.candidate_store import CandidateStore
from backend.app.config import PROJECT_ROOT
from backend.app.database import database_engine, migrate
from backend.app.job_normalization import normalize_job
from backend.app.job_repository import JobRepository
from backend.app.main import app
from backend.app.matching.domain import SkillLexicon, load_rules
from backend.app.matching.engine import Component, assess, calculate_score
from backend.app.matching.requirements import extract_requirements
from backend.app.matching.store import MatchStore
from backend.app.schema_v1 import jobs
from backend.tests.matching_fixtures import CASES, NOW, fictional_candidate, fictional_job


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_eligibility_benchmark(case):
    rules = load_rules()
    result = assess(fictional_job(case), fictional_candidate(), rules, SkillLexicon(rules), NOW)
    assert result["eligibility"] == case["expected"], result["requirements"]
    if "disposition" in case:
        assert result["disposition"] == case["disposition"]


def test_score_validation_and_unknown_evidence():
    rules = load_rules()
    with pytest.raises(ValueError, match="sum to 100"):
        type(rules).model_validate({**rules.model_dump(), "weights": {**rules.weights, "skills": 99}})
    components = {"skills": Component(100, "evaluated", ""), "projects": Component(None, "unavailable", ""),
                  "experience": Component(None, "not_applicable", ""), "role": Component(100, "evaluated", ""),
                  "preferred": Component(0, "evaluated", "")}
    score = calculate_score(components, rules.weights, sufficient=True)
    assert score["score"] == 62.5 and score["applicable_weight"] == 80
    assert score["components"]["projects"]["contribution"] == 0
    assert calculate_score(components, rules.weights, sufficient=False)["score"] is None


def test_confirmed_academic_failure_cannot_be_overridden_and_resume_scores_are_distinct():
    rules = load_rules()
    candidate = fictional_candidate()
    candidate.resumes = [{
        "id": identifier, "name": f"Fixture {identifier}", "version": identifier,
        "skills": [{"label": skill, "canonical": skill, "source": "resume", "resume_id": identifier}],
        "projects": [], "target_roles": [role], "experience_present": False, "qualifications": [],
        "parse_status": "parsed",
    } for identifier, skill, role in [(1, "PyTorch", "AI Engineer"), (2, "Python", "Python Developer")]]
    lexicon = SkillLexicon(rules)
    case = fictional_job({"description": "Python required."})
    match = assess(case, candidate, rules, lexicon, NOW)
    assert match["recommended_resume"]["id"] == 2
    assert match["alternative_resume_score"] < match["recommended_resume"]["score"]
    failed = assess({**case, "description": "Python required. Minimum CGPA 8.5/10."}, candidate, rules, lexicon, NOW)
    assert failed["eligibility"] == "INELIGIBLE" and failed["disposition"] == "SKIP"
    assert failed["recommended_resume"] is None
    assert failed["score"]["score"] == match["score"]["score"]
    candidate.provenance.pop("education")
    assert assess({**case, "description": "Minimum CGPA 8.5/10."}, candidate, rules, lexicon, NOW)["eligibility"] == "NEEDS_REVIEW"


def test_vacancy_and_some_semantic_edge_cases():
    rules = load_rules()
    lexicon = SkillLexicon(rules)
    requirements = extract_requirements({"description": "Requirements\nPython or Java\nAWS preferred, not mandatory."}, lexicon)
    assert [(r.kind, r.priority) for r in requirements] == [("skills", "mandatory"), ("skills", "preferred")]
    assert requirements[0].value["all_of"] == [["Python", "Java"]]
    job = fictional_job({"description": "Python required. Apply by 2026-11-28."})
    result = assess(job, fictional_candidate(), rules, lexicon, NOW)
    assert result["eligibility"] == "ELIGIBLE" and result["disposition"] == "SKIP"


def test_live_review_patterns_and_non_exhaustive_history():
    rules = load_rules()
    lexicon = SkillLexicon(rules)
    job = fictional_job({"description": "*Requirements* :\nPython\nResponsibilities\nClarify requirements with teammates.\nApply Now: https://example.invalid"})
    requirements = extract_requirements(job, lexicon)
    assert not any(req.kind == "other" for req in requirements)
    assert any(req.kind == "skills" and req.priority == "mandatory" for req in requirements)
    candidate = fictional_candidate()
    candidate.profile["education"][0]["graduation_status"] = None
    job["description"] = "Currently pursuing a Master's degree required."
    assert assess(job, candidate, rules, lexicon, NOW)["eligibility"] == "NEEDS_REVIEW"
    candidate.provenance.pop("personal.career_level")
    job["description"] = "2 years of professional experience required."
    assert assess(job, candidate, rules, lexicon, NOW)["eligibility"] == "NEEDS_REVIEW"


@pytest.fixture
def store():
    directory = PROJECT_ROOT / "cache" / "temp"
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as storage:
        path = Path(storage)
        engine = database_engine(path / "isolated.db")
        migrate(engine)
        try:
            candidate = CandidateStore(engine, path / "resumes", path / "temp")
            candidate.patch_profile({"skills": [{"original_name": "Python", "verification": "confirmed"}],
                                    "education": [{"institution": "Fictional University", "cgpa": 7.17, "cgpa_scale": 10}]})
            catalog = JobRepository(engine)
            run = catalog.start_run({})
            for slug, description in (("eligible", "Python required."), ("ineligible", "Minimum CGPA 8.5/10. Python required.")):
                catalog.save_discovery(run, slug, normalize_job({
                    "title": "Python Developer", "company": "Imaginary Labs", "company_slug": "imaginary",
                    "location": "Bengaluru", "work_mode": "onsite", "employment_type": "full_time",
                    "description": description,
                }), [0], detail=True)
            catalog.update_vacancies([{"slug": "eligible", "status": "open"}, {"slug": "ineligible", "status": "open"}],
                                     {"eligible", "ineligible"})
            yield candidate
        finally:
            engine.dispose()


def test_storage_reuse_and_invalidation(store):
    assert {"match_runs", "match_assessments", "match_run_jobs"} <= set(inspect(store.engine).get_table_names())
    with store.engine.connect() as connection:
        assert connection.scalar(text("select version_num from alembic_version")) == "0007"
    assert MatchStore(store).run()["evaluated"] == 2
    assert MatchStore(store).run()["reused"] == 2
    assert MatchStore(store).stats()["assessment_versions"] == 2
    with store.engine.begin() as connection:
        connection.execute(update(jobs).where(jobs.c.id == 1).values(description="Django required."))
    assert MatchStore(store).current(1)["stale"]
    assert MatchStore(store).run()["evaluated"] == 1
    store.patch_profile({"skills": [{"original_name": "Django"}]})
    assert MatchStore(store).stats()["stale"] == 2
    rules = load_rules()
    edited = rules.model_copy(update={"version": "fixture"})
    assert MatchStore(store, edited).run()["evaluated"] == 2
    assert MatchStore(store, edited, now=NOW + timedelta(days=30)).stats()["stale"] == 2


def test_match_api_is_private_and_filters_recommendations(store, monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, get_candidate_store, lambda: store)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 54321)) as client:
        assert client.get("/api/recommendations", headers={"origin": "https://example.invalid"}).status_code == 403
        result = client.post("/api/matches/evaluate-all")
        assert result.status_code == 200 and result.json()["evaluated"] == 2
        recommendations = client.get("/api/recommendations")
        assert recommendations.headers["cache-control"] == "no-store"
        assert [item["job_id"] for item in recommendations.json()["items"]] == [1]
        results = client.get("/api/matches", params={"eligibility": "INELIGIBLE", "company": "imaginary", "limit": 1})
        assert [item["job_id"] for item in results.json()["items"]] == [2]
        assert client.get("/api/matches/stats").json()["assessment_versions"] == 2
        assert client.get("/api/jobs/2/requirements").json()["requirements"]
        assert client.get("/api/jobs/2/match").json()["assessment"]["hard_failures"]
        assert client.get("/api/match-runs").json()["total"] == 1


def test_dashboard_filters_combined_data_and_guards_writes(store, monkeypatch):
    from backend.app.jobs_api import get_repository

    monkeypatch.setitem(app.dependency_overrides, get_candidate_store, lambda: store)
    monkeypatch.setitem(app.dependency_overrides, get_repository, lambda: JobRepository(store.engine))
    with TestClient(app, base_url="http://127.0.0.1:5173", client=("127.0.0.1", 54321)) as client:
        assert client.post("/api/jobs/ingest", headers={"Origin": "https://example.invalid"}, json={}).status_code == 403
        assert client.post("/api/matches/evaluate-all", headers={"Origin": "http://127.0.0.1:5173"}).status_code == 200
        overview = client.get("/api/dashboard/overview")
        assert overview.headers["cache-control"] == "no-store"
        assert overview.json()["catalog"]["jobs"] == 2
        assert overview.json()["recommended"] == 1
        filtered = client.get("/api/dashboard/jobs?company=imaginary&eligibility=INELIGIBLE&sort=score&limit=1").json()
        assert filtered["total"] == 1
        assert filtered["items"][0]["match"]["eligibility"] == "INELIGIBLE"
        assert "description" not in filtered["items"][0]
        skipped = client.get("/api/dashboard/decisions?mode=skipped&reason=eligibility").json()
        assert skipped["total"] == 1
        assert skipped["items"][0]["assessment"]["hard_failures"]
