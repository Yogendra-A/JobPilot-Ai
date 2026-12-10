from datetime import datetime, timezone
from contextlib import closing
from pathlib import Path
import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.candidate_store import CandidateError
from backend.app.backups import Backups
from backend.app.discovery_policy import RestrictedPersistence, require_job_persistence
from backend.app.jobs_api import get_repository
from backend.app.job_normalization import normalize_job, web_url
from backend.app.job_repository import JobRepository
from backend.app.main import app
from backend.app.schema_v2 import resume_blobs, resumes
from backend.app.schema_v4 import drafts, versions
from backend.app.schema_v5 import applications, events
from backend.app.tracker_models import Create, Edit, FollowUp, Stage, TrackerSettings, Transition
from backend.app.tracker_reporting import reporting
from backend.app.tracker_store import Tracker
from backend.tests.test_matching import store


def seed_materials(candidate):
    with candidate.engine.begin() as db:
        db.execute(resume_blobs.insert().values(sha256="a" * 64, storage_key="fixture.pdf", size_bytes=10))
        db.execute(resumes.insert().values(id=1, candidate_id=1, sha256="a" * 64, name="Fictional resume",
                   resume_type="GENERAL", target_roles=[], active=True, original_filename="fixture.pdf",
                   uploaded_at="2025", updated_at="2025", parse_status="pending", parse_warnings=[], page_count=0))
        db.execute(drafts.insert().values(id=1, job_id=1, created_at="2025"))
        for version in (1, 2):
            db.execute(versions.insert().values(draft_id=1, version=version, candidate_version="fixture",
                       resume_version="fixture", fingerprint="fixture", settings={"job_id": 1, "resume_id": 1, "material": "email"},
                       generated_text="Fictional draft", text=f"Fictional draft {version}", provider="fixture", evidence=[],
                       warnings=[], status="draft", updated_at="2025"))


@pytest.fixture
def tracker(store):
    seed_materials(store)
    return Tracker(store.engine)


def create(tracker, **kwargs):
    return tracker.create(Create(**({"company": "Example Labs", "title": "Engineer", "source": "Referral"} | kwargs)))


def test_manual_catalog_duplicates_and_snapshot(tracker):
    manual = create(tracker, application_url="https://example.invalid/jobs/one?utm_source=test")
    with pytest.raises(CandidateError, match="possible_duplicate"):
        create(tracker, application_url="https://example.invalid/jobs/one")
    assert create(tracker, application_url="https://example.invalid/jobs/two")["id"] != manual["id"]
    assert create(tracker, application_url="https://example.invalid/jobs/one", allow_duplicate=True)["id"] != manual["id"]
    job = tracker.create(Create(job_id=1, resume_id=1))
    assert job["title"] == "Python Developer" and job["resume_snapshot"]["version"] == 1
    with pytest.raises(CandidateError, match="possible_duplicate"):
        tracker.create(Create(job_id=1))
    with pytest.raises(CandidateError, match="submission_confirmation_required"):
        tracker.transition(job["id"], Transition(revision=1, status="APPLIED", application_date="2025-01-02"))
    updated = tracker.transition(job["id"], Transition(revision=1, status="APPLIED", application_date="2025-01-02",
                                                       confirm_submission=True))
    edited = tracker.edit(job["id"], Edit(revision=updated["revision"], title="Updated title", resume_id=None))
    assert edited["title"] != edited["submission_snapshot"]["title"]
    assert edited["resume_snapshot"] is None and edited["submission_snapshot"]["resume_snapshot"]["version"] == 1
    corrected = tracker.transition(job["id"], Transition(revision=edited["revision"], status="PREPARING",
                                                          correction=True, clear_submission=True, notes="Entered in error."))
    assert corrected["application_date"] is None
    timeline = tracker.timeline(job["id"], 30, 0)["items"]
    assert timeline[0]["kind"] == "correction" and timeline[0]["previous_status"] == "APPLIED"
    assert any(event["kind"] == "application_submitted" for event in timeline)


@pytest.mark.parametrize("record", [
    {"provider": "HIRINGANT"}, {"source": "HiringAnt MCP Public"}, {"slug": "Hiring-Ant:synthetic"},
    {"metadata": {"provider_id": "hiringant/synthetic"}},
    {"provenance": {"provider": "HiringAnt Jobs"}},
    {"application_url": "https://WWW.HIRINGANT.AI.:443/JOBS/apply/synthetic?ref=manual"},
    {"source_url": "https://api.hiringant.ai/v1/%6Aobs/synthetic"},
    {"application_url": "https://%68iringant.ai/jobs/apply/synthetic"},
    {"application_url": "https://%77ww.hiringant%2Eai.:443/%6Aobs/apply/synthetic"},
    {"application_url": "https://hiringant\u3002ai/jobs/synthetic"},
    {"metadata": {"provider_id": "//%68iringant.ai/job/synthetic"}},
    {"source": "//%68iringant.ai/jobs/synthetic?next=https://example.invalid"},
    {"source": "hiringant.ai/jobs/synthetic?next=https://example.invalid"},
])
def test_restricted_structured_provenance(record):
    with pytest.raises(RestrictedPersistence):
        require_job_persistence(record)


@pytest.mark.parametrize("url", [
    "https://example.invalid@hiringant.ai/jobs/synthetic",
    "https://%2fhiringant.ai/jobs/synthetic",
    "https:///hiringant.ai/jobs/synthetic",
    "https://hiringant.ai:99999/jobs/synthetic",
    "https://hiringant.ai:/jobs/synthetic",
    "https://hiringant.ai\\jobs/synthetic",
    "https://hiringant..ai/jobs/synthetic",
    "https://[::1]example.invalid/jobs/synthetic",
    "http:443",
    "https://fixture host.invalid/apply",
])
def test_invalid_structured_authority_is_rejected(url):
    with pytest.raises(RestrictedPersistence, match="restricted_provider_persistence") as denied:
        require_job_persistence({"application_url": url})
    assert "invalid or ambiguous authority" in denied.value.message
    assert web_url(url) is None


@pytest.mark.parametrize("url", [
    "https://hiringant.ai.example.invalid/jobs/synthetic",
    "https://example.invalid/jobs/hiringant.ai",
    "https://%65xample.invalid/jobs/synthetic",
    "https://freehire.me/jobs/synthetic",
    "http://[::1]:8000/jobs/synthetic",
])
def test_legitimate_structured_urls_remain_allowed(url):
    require_job_persistence({"source": "Manual", "application_url": url, "description": "HiringAnt is ordinary text."})
    assert web_url(url) == url


@pytest.mark.parametrize("prefix", ["https://", "//", ""])
def test_tracker_accepts_structured_source_with_nested_url_in_query(tracker, prefix):
    source = prefix + "jobs.example.invalid/open?region=india&next=https://freehire.me#role"
    listing = "https://freehire.me/jobs/synthetic?region=india&next=https://example.invalid"
    assert create(tracker, source=source, application_url=listing)["source"] == source
    assert normalize_job({"source": "freehire_mcp", "apply_url": listing})["application_url"] == listing
    assert web_url(source) == (source if prefix == "https://" else None)


@pytest.mark.parametrize("url", [
    "https://www.hiringant.ai/jobs/apply/audit-synthetic",
    "https://%68iringant.ai/jobs/apply/audit-synthetic",
    "https://%2fexample.invalid/jobs/apply/audit-synthetic",
    "https://example.invalid@hiringant.ai/jobs/apply/audit-synthetic",
])
def test_restricted_tracker_roundtrip_never_reaches_sqlite_csv_or_backup(store, monkeypatch, url):
    repository = JobRepository(store.engine)
    monkeypatch.setitem(app.dependency_overrides, get_repository, lambda: repository)
    marker = "SYNTHETIC_HIRINGANT_REMEDIATION_SENTINEL"
    path = "/api/applications"
    manual = {"title": "Fictional Analyst", "company": "Fixture Company", "source": "Manual",
              "description": "Python and software engineering. HiringAnt is just text here.",
              "application_url": "https://hiringant.ai.example.invalid/jobs/synthetic"}
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 62000)) as client:
        assert client.post(path, json={"job_id": 1}).status_code == 201
        good = client.post(path, json=manual)
        assert good.status_code == 201
        row = good.json()
        for fields in ({"source": "HiRiNg AnT Jobs"}, {"source": "Manual", "application_url": url}):
            denied = client.post(path, json={**manual, **fields, "description": marker, "allow_duplicate": True})
            assert denied.status_code == 422
        denied = client.patch(f'{path}/{row["id"]}', json={"revision": row["revision"], "application_url": url,
                                                             "title": "Must not apply", "description": marker})
        assert denied.status_code == 422
        current = client.get(f'{path}/{row["id"]}').json()
        assert current["revision"] == row["revision"] and current["title"] == row["title"]
        csv = f"company,title,source,application_url,description\nExample,Approved row,Manual,,safe\nExample,Restricted,Manual,{url},{marker}\n"
        preview = client.post(path+"/import/preview", json={"csv": csv}).json()
        assert preview["ready"] == 1 and preview["rows"][1]["code"] == "restricted_provider_persistence"
        denied = client.post(path+"/import/confirm", json={"csv": csv, "preview_id": preview["preview_id"], "confirm": True})
        assert denied.status_code == 422 and denied.json()["detail"]["code"] == "restricted_provider_persistence"
        assert client.get(path).json()["total"] == 2
        assert marker not in client.get(path+"/export").text
    run = repository.start_run({})
    with pytest.raises(RestrictedPersistence):
        repository.save_discovery(run, "catalog-synthetic",
                                  normalize_job({"description": marker}) | {"application_url": url}, [0], detail=False)
    db = Path(store.engine.url.database)
    backups = Backups(db, db.parent / "policy-backups")
    snapshot = backups.resolve(backups.create()["name"])
    for filename in (db, snapshot):
        with closing(sqlite3.connect(filename.as_uri() + "?mode=ro", uri=True)) as connection:
            assert all(marker not in line for line in connection.iterdump())


def test_deadlines_time_zone_rounds_and_tasks(tracker):
    tracker.set_zone(TrackerSettings(timezone="Asia/Kolkata"))
    item = create(tracker)
    scheduled = tracker.record(item["id"], "stage", Stage(kind="technical_interview", name="Round one",
        start="2025-06-02T10:00:00+05:30", status="scheduled"))
    assert scheduled["payload"]["start"] == "2025-06-02T04:30:00Z"
    tracker.record(item["id"], "stage", Stage(kind="hr_interview", name="Round two", start="2025-06-03T12:00:00Z"))
    tracker.record(item["id"], "stage", Stage(kind="online_assessment", name="Quiz", deadline="2025-06-01"))
    followup = tracker.record(item["id"], "followup", FollowUp(purpose="Check in", due="2025-05-31", priority="high"))
    today = datetime(2025, 6, 1, 17, tzinfo=timezone.utc)
    stats, tasks = reporting(tracker, today)
    assert stats["assessments_pending"] == 1 and stats["interviews_scheduled"] == 2
    assert not next(t for t in tasks if t["name"] == "Quiz")["overdue"]
    assert next(t for t in tasks if t["name"] == "Check in")["overdue"]
    assert next(t for t in reporting(tracker, datetime(2025,6,1,19,tzinfo=timezone.utc))[1] if t["name"]=="Quiz")["overdue"]
    tracker.record(item["id"], "followup", FollowUp(purpose="Check in", due="2025-05-31",
        status="completed", completed_on="2025-06-01"), followup["id"])
    assert reporting(tracker, today)[0]["overdue_followups"] == 0
    assert tracker.timeline(item["id"], 30, 0)["items"][0]["kind"] == "followup_completed"
    with pytest.raises(ValueError, match="UTC offset"):
        Stage(kind="technical_interview", name="Ambiguous", start="2025-06-03T12:00:00")


def test_analytics_rates_denominators_and_missing(tracker):
    create(tracker, title="Shortlist")
    for index in range(5):
        item = create(tracker, title=f"Engineer {index}", application_date="2025-01-01", status="APPLIED",
                      confirm_submission=True, role_category="Software")
        if index < 3:
            tracker.transition(item["id"], Transition(revision=item["revision"], status="INTERVIEW" if index == 0 else "APPLICATION_ACKNOWLEDGED",
                                                        occurred_on=f"2025-01-0{index+2}"))
    stats, tasks = reporting(tracker)
    assert stats["submitted"] == 5 and stats["by_week"] == {"2024-12-30": 5}
    assert stats["by_role"] == {"Software": 5} and stats["by_location"] == {"Unspecified": 5}
    assert stats["response"] == {"count": 3, "uncaptured": 2, "denominator": 5, "rate": 0.6}
    assert stats["interview"]["rate"] == 0.2
    assert stats["response_time"] == {"samples": 3, "average_days": 2.0}
    assert sum(task["kind"] == "awaiting_response" for task in tasks) == 2


def test_private_api_csv_materials_and_pagination(tracker, monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, get_repository, lambda: JobRepository(tracker.engine))
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 62000)) as client:
        base = "/api/applications"
        assert client.get(base, headers={"Origin": "https://example.invalid"}).status_code == 403
        assert client.post(base, json={"company": "EX", "title": "x", "source": "x", "application_url": "javascript:bad()"}).status_code == 422
        result = client.post(base, json={"job_id": 1, "resume_id": 1})
        assert result.status_code == 201 and result.headers["cache-control"] == "no-store"
        path = base + "/" + str(result.json()["id"])
        assert client.post(path + "/materials", json={"draft_id":1,"version":3}).status_code == 422
        linked = client.post(path + "/materials", json={"draft_id":1,"version":2})
        assert linked.json()["payload"]["text"] == "Fictional draft 2"
        assert client.post(path + "/materials", json={"draft_id":1,"version":2}).status_code == 409
        assert client.post(path + "/notes", json={"notes":"Manual note"}).status_code == 200
        assert client.post(path + "/contacts", json={"name":"Example", "email":"example@example.invalid"}).status_code == 201
        revision = client.get(path).json()["revision"]
        applied = client.post(path + "/transition", json={"revision": revision, "status":"APPLIED",
            "application_date":"2025-01-02","confirm_submission":True}).json()
        assert applied["submission_snapshot"]["draft_versions"] == [{"draft_id":1,"version":2}]
        assert client.get(base + "?q=Python&limit=1").json()["total"] == 1
        assert client.get(base + "?q=Python&limit=1&offset=1").json()["items"] == []
        assert client.patch(path, json={"revision":revision,"archived":True}).status_code == 409
        assert client.patch(path, json={"revision":applied["revision"],"archived":True}).json()["archived"]
        assert client.get(base + "?archived=true").json()["total"] == 1

        raw = "company,title,source,status,application_date\n=Example,Engineer,Email,APPLIED,2025-01-01\n=Example,Engineer,Email,APPLIED,2025-01-01\nBad,Engineer,Email,SENT,yesterday\n"
        assert client.post(base+"/import/preview",json={"csv":"company,title\nA,B"}).status_code == 422
        plan = client.post(base+"/import/preview",json={"csv":raw}).json()
        assert [row["state"] for row in plan["rows"]] == ["ready","duplicate","invalid"]
        request = {"csv":raw,"preview_id":plan["preview_id"],"confirm":True}
        assert client.post(base+"/import/confirm",json=request).status_code == 422
        request["confirm_submissions"] = True
        assert client.post(base+"/import/confirm",json=request).json()["created"] == 1
        assert client.post(base+"/import/confirm",json=request).status_code == 409
        response = client.get(base+"/export")
        assert "'=Example" in response.text and "attachment" in response.headers["content-disposition"]
        assert response.headers["cache-control"] == "no-store"
    with tracker.engine.connect() as db:
        assert len(db.execute(select(applications)).all()) == 2
        assert len(db.execute(select(events)).all()) >= 8
