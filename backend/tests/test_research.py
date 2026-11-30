from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import update

from backend.app.job_repository import JobRepository
from backend.app.jobs_api import get_repository
from backend.app.main import app
from backend.app.schema_v6 import research
from backend.app.tracker_models import Create
from backend.app.tracker_store import Tracker
from backend.tests.test_matching import store


def test_manual_research_workflow(store, monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, get_repository, lambda: JobRepository(store.engine))
    application = Tracker(store.engine).create(Create(job_id=1))
    base = "/api/research"
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 54321)) as client:
        assert client.get(base + "/providers", headers={"Origin": "https://example.invalid"}).status_code == 403
        assert client.get(base + "/providers").headers["cache-control"] == "no-store"
        path = base + "/jobs/1"
        workspace = client.get(path + "/contacts").json()
        assert workspace["suggestions"] and not workspace["contacts"]
        assert client.post(path + "/discover", json={}).json()["retrieved"] == 0
        company = base + "/companies/" + str(workspace["company_id"])
        assert client.post(company, json={"employer":workspace["company"], "source_url":"https://example.invalid/careers",
            "excerpt":"Fictional career evidence", "reviewed_identity":True}).status_code == 201
        assert client.get(company).json()[0]["payload"]["verification"] == "USER_CONFIRMED"
        payload = {"name":"Fictional Recruiter", "employer":workspace["company"], "role":"Campus recruitment",
                   "source_url":"https://example.invalid/source", "excerpt":"Fictional campus recruitment"}
        assert client.post(path + "/contacts", json=payload | {"source_url":"file:///secret"}).status_code == 422
        assert client.post(path + "/contacts", json=payload | {"email":"fake@example.invalid"}).status_code == 422
        cid = client.post(path + "/contacts", json=payload).json()["id"]
        assert client.post(path + "/contacts", json=payload).json()["possible_duplicates"] == [cid]
        contact = base + "/contacts/" + str(cid)
        assert client.post(contact + "/link", json={"application_id":application["id"]}).status_code == 409
        assert client.post(contact + "/approve", json={"confirmed_identity":True}).json()["approval"] == "approved"
        assert client.post(contact + "/link", json={"application_id":application["id"]}).status_code == 200
        assert client.post(contact + "/outreach", json={"event":"email_sent", "confirmed":False}).status_code == 422
        draft = client.post(contact + "/draft", json={"material":"connection"}).json()["text"]
        assert "Fictional Recruiter" in draft and "responsible" not in draft
        assert client.get(contact).json()["history"] == []
        for version in (1,2):
            response = client.post(contact + "/drafts", json={"material":"connection","text":draft+f" ({version})",
                                                              "application_id":application["id"]})
            assert response.status_code==201 and response.json()["version"]==version
        assert [row["payload"]["version"] for row in client.get(contact+"/drafts").json()]==[2,1]
        assert client.post(contact + "/outreach", json={"event":"email_sent", "confirmed":True}).status_code == 201
        assert len(client.get(contact).json()["history"]) == 1
        conflict = client.post(path + "/contacts", json=payload | {"employer":"Different employer"}).json()["id"]
        assert client.post(base + f"/contacts/{conflict}/approve", json={"confirmed_identity":True}).status_code == 409
        with store.engine.begin() as db:
            data = client.get(contact).json()["payload"]
            data["verified_at"] = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
            db.execute(update(research).where(research.c.id == cid).values(payload=data))
        assert client.get(contact).json()["verification"] == "STALE"
        assert all(row["stale"] for row in client.get(contact+"/drafts").json())
        assert client.post(contact + "/draft", json={"material":"email"}).status_code == 409


def test_freehire_timeout_records_failure(store, monkeypatch):
    from backend.app import research_api
    from backend.app.mcp.freehire_client import FreehireUnavailableError
    from backend.app.schema_v1 import companies

    class OfflineClient:
        async def list_tools(self):
            raise FreehireUnavailableError("timeout")

    with store.engine.begin() as db:
        db.execute(update(companies).values(freehire_slug="imaginary"))
    monkeypatch.setattr(research_api, "make_client", lambda settings: OfflineClient())
    monkeypatch.setitem(app.dependency_overrides, get_repository, lambda: JobRepository(store.engine))
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 54321)) as client:
        result = client.post("/api/research/jobs/1/freehire").json()
        assert result["failures"] == 1 and result["retrieved"] == 0
        assert client.get("/api/research/runs").json()[0]["payload"]["error"] == "FreehireUnavailableError"
