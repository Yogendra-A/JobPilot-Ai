import asyncio
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app.automation import Automation, Definition, NotificationSettings, eligible, next_slot, reminder_bucket
from backend.app.database import IngestionBusy, ingestion_lock
from backend.app.job_repository import JobRepository
from backend.app.jobs_api import get_repository
from backend.app.main import app
from backend.app.schema_v7 import notifications, runs, schedules
from backend.app.tracker_store import Tracker
from backend.app.tracker_models import Create, FollowUp
from backend.tests.test_matching import store

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def test_schedule_slots_and_validation():
    schedule = Definition(name="Morning",kind="discovery",times=["08:00"],weekdays=[0])
    assert next_slot(schedule,NOW).isoformat() == "2026-12-07T02:30:00+00:00"
    with pytest.raises(ValueError):
        Definition(name="Bad",kind="discovery",times=["24:00"])
    with pytest.raises(ValueError):
        Definition(name="Bad",kind="discovery",times=["08:00"],timezone="Wrong/Zone")


def test_catchup_restart_lock_and_notification_dedupe(store):
    service = Automation(JobRepository(store.engine),store)
    application = Tracker(store.engine).create(Create(company="Fixture",title="Engineer",source="Referral"))
    Tracker(store.engine).record(application["id"],"followup",FollowUp(purpose="Check in",due="2026-11-30"))
    schedule = service.save_schedule(Definition(name="Local",kind="followups",times=["08:00"],enabled=True),
                                     now=datetime(2026,11,30,1,tzinfo=timezone.utc))
    with store.engine.begin() as db:
        db.execute(insert(runs).values(kind="weekly",trigger="manual",status="running",started_at="2026-11-29",result={}))
    with ingestion_lock(service.path.with_suffix(".automation.db")):
        with pytest.raises(IngestionBusy):
            asyncio.run(service.run("weekly",now=NOW))
    first = asyncio.run(service.run("followups","scheduled",schedule["id"],now=NOW))
    assert first["result"]["notifications"] == 1
    assert service.rows(runs)[1]["status"] == "interrupted"
    assert asyncio.run(service.run("followups","scheduled",schedule["id"],now=NOW)) is None
    assert service.rows(schedules)[0]["next_at"].startswith("2026-12-01")
    assert asyncio.run(service.run("followups",now=NOW))["result"]["notifications"] == 0
    assert len(service.rows(notifications)) == 1
    assert asyncio.run(service.run("weekly",now=NOW))["result"]["submitted"] == 0


def test_eligibility_and_reminder_preferences():
    item = dict(stale=False,vacancy_status="open",eligibility="ELIGIBLE",disposition="PRIORITIZE",
                preference_suitability="ALIGNED",overall_score=82)
    assert eligible(item,80)
    assert not eligible(item,85)
    assert not eligible(item|{"eligibility":"INELIGIBLE"},0)
    task = {"due":"2026-11-30","overdue":False,"timezone":"Asia/Kolkata"}
    assert reminder_bucket(task,NOW,NotificationSettings()) == "today"
    assert reminder_bucket(task,NOW,NotificationSettings(date_only=False)) is None
    assert reminder_bucket(task|{"due":"2026-11-30T06:00:00Z"},NOW,NotificationSettings()) == "2h"


def test_automation_routes_and_read_state(store,monkeypatch):
    monkeypatch.setitem(app.dependency_overrides,get_repository,lambda:JobRepository(store.engine))
    service = Automation(JobRepository(store.engine),store)
    with store.engine.begin() as db:
        rid = db.scalar(insert(runs).values(kind="weekly",trigger="manual",status="completed",started_at="2026-11-30",result={}).returning(runs.c.id))
        service.notify(db,rid,"fixture","weekly","Fixture","Test")
    with TestClient(app,base_url="http://127.0.0.1:8000",client=("127.0.0.1",54321)) as client:
        assert client.get("/api/automation/status").json()["active"] is False
        assert client.get("/api/notifications",headers={"Origin":"https://example.invalid"}).status_code == 403
        response = client.get("/api/notifications")
        assert response.headers["cache-control"] == "no-store" and response.json()["unread"] == 1
        assert client.post("/api/notifications/read-all").json()["updated"] == 1
        assert client.get("/api/notifications").json()["unread"] == 0
        data = dict(name="Test",kind="deadlines",times=["09:00"],enabled=True)
        schedule = client.post("/api/automation/schedules",json=data).json()
        assert schedule["next_at"]
        assert not client.patch(f'/api/automation/schedules/{schedule["id"]}',json=data|{"enabled":False}).json()["next_at"]


def test_scheduler_tick_coalesces_disabled_and_missed_slots(store):
    service = Automation(JobRepository(store.engine),store)
    earlier = datetime(2026,11,25,1,tzinfo=timezone.utc)
    for name, enabled, catch_up in [("Catch up",True,True),("Skip",True,False),("Disabled",False,True)]:
        service.save_schedule(Definition(name=name,kind="weekly",times=["08:00","13:00"],enabled=enabled,
                                         catch_up=catch_up),now=earlier)
    asyncio.run(service.tick(now=NOW))
    asyncio.run(service.tick(now=NOW))
    entries = service.rows(runs)
    assert len(entries) == 1 and entries[0]["trigger"] == "scheduled"
    assert all(not entry["next_at"] or entry["next_at"] > "2026-11-30T05:00" for entry in service.rows(schedules))
