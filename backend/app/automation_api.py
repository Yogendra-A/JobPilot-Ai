import asyncio
import json
import os
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select, update
from starlette.responses import PlainTextResponse

from .automation import Automation, Definition, Kind, NotificationSettings, PRESETS
from .candidate_api import PrivateRoute
from .candidate_store import CandidateError
from .database import IngestionBusy, ingestion_lock
from .job_normalization import now_utc
from .jobs_api import DATABASE_PATH, Repository, get_repository
from .schema_v7 import notifications, runs, schedules
from .tracker_models import Input

router = APIRouter(prefix="/api", route_class=PrivateRoute)


def get_automation(repository: Repository):
    return Automation(repository)


Runner = Annotated[Automation, Depends(get_automation)]


async def scheduler():
    while True:
        repository = await asyncio.to_thread(get_repository)
        await Automation(repository).tick()
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app):
    lock = (ingestion_lock(DATABASE_PATH.with_suffix(".server.db"))
            if os.getenv("JOBPILOT_MANAGED_SERVER") == "1" else nullcontext())
    with lock:
        task = asyncio.create_task(scheduler()) if os.getenv("JOBPILOT_SCHEDULER") == "inapp" else None
        app.state.automation_scheduler = task
        try:
            yield
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


class Launch(Input):
    kind: Kind
    bounded: bool = False


class Read(Input):
    read: bool = True
    dismissed: bool | None = None


@router.get("/automation/status")
def status(service: Runner, request: Request):
    task = getattr(request.app.state, "automation_scheduler", None)
    return {"active": bool(task and not task.done()), "mode": os.getenv("JOBPILOT_SCHEDULER", "off"),
            "next": min((row["next_at"] for row in service.rows(schedules) if row["enabled"] and row["next_at"]), default=None),
            "latest": service.rows(runs, runs.c.kind=="discovery", limit=1),
            "last_success":service.rows(runs, runs.c.status=="completed", limit=1),
            "failed":service.rows(runs, runs.c.status.in_(["failed","partial","degraded","interrupted"]), limit=5)}


@router.get("/automation/schedules")
def list_schedules(service: Runner):
    return {"items":service.rows(schedules),"presets":[item.model_dump() for item in PRESETS]}


@router.post("/automation/schedules", status_code=201)
def create_schedule(service: Runner, data: Definition):
    return service.save_schedule(data)


@router.patch("/automation/schedules/{sid}")
def edit_schedule(service: Runner, sid: int, data: Definition):
    if not service.rows(schedules,schedules.c.id==sid):
        raise CandidateError("schedule_not_found",404)
    return service.save_schedule(data,sid)


async def launch(service, kind, trigger="manual", bounded=False):
    try:
        return await service.run(kind,trigger,bounded=bounded)
    except IngestionBusy:
        raise CandidateError("automation_busy",409) from None


@router.post("/automation/run-now")
async def run_now(service: Runner, data: Launch):
    return await launch(service,data.kind,bounded=data.bounded)


@router.get("/automation/runs")
def list_runs(service: Runner, limit: Annotated[int,Query(ge=1,le=100)]=30):
    return service.rows(runs,limit=limit)


@router.get("/automation/runs/{rid}")
def run_detail(service: Runner, rid: int):
    records = service.rows(runs,runs.c.id==rid)
    if not records:
        raise CandidateError("automation_run_not_found",404)
    return records[0]


@router.post("/automation/runs/{rid}/retry")
async def retry(service: Runner, rid: int):
    row = run_detail(service,rid)
    if row["status"] not in {"failed","partial","degraded","interrupted"}:
        raise CandidateError("only_incomplete_runs_can_retry",409)
    return await launch(service,row["kind"],"retry",bounded=True)


@router.get("/automation/digests")
def digests(service: Runner):
    recent = service.rows(runs,runs.c.kind.in_(["weekly","discovery"]),runs.c.ended_at.is_not(None),limit=100)
    days = {}
    for row in recent:
        if row["kind"] != "discovery":
            continue
        day = datetime.fromisoformat(row["started_at"]).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
        digest = days.setdefault(day, {"date":day,"new":0,"updated":0,"review":0,"skipped":0,"run_ids":[],
                                       "recommendations":{},"limitations":[]})
        result = row["result"]
        search = result.get("search",{})
        digest["run_ids"].append(row["id"])
        for field, key in (("new","inserted"),("updated","updated")):
            digest[field] += search.get(key,0)
        for field in ("review","skipped"):
            digest[field] += result.get(field,0)
        for job in result.get("recommendations",[]):
            digest["recommendations"].setdefault(job["job_id"],job)
        if search.get("capped"):
            digest["limitations"].append(f"Run {row['id']} capped search pagination.")
        if row["status"] != "completed":
            digest["limitations"].append(f"Run {row['id']} {row['status']}.")
    for digest in days.values():
        digest["recommendations"] = sorted(digest["recommendations"].values(),key=lambda job:-job["overall_score"])
    return {"daily":list(days.values()),"weekly":[row for row in recent if row["kind"]=="weekly"]}


@router.get("/automation/digests/{rid}/export")
def export(service: Runner,rid: int):
    row = run_detail(service,rid)
    body = "\n".join("    "+line for line in json.dumps(row["result"],ensure_ascii=False,indent=2).splitlines())
    return PlainTextResponse(f"# JobPilot {row['kind']} report\n\n{row['started_at']} · {row['status']}\n\n{body}\n",
        media_type="text/markdown",headers={"Content-Disposition":f'attachment; filename="jobpilot-run-{rid}.md"'})


@router.get("/notifications/settings")
def notification_settings(service: Runner):
    return service.settings()


@router.patch("/notifications/settings")
def configure_notifications(service: Runner,data: NotificationSettings):
    return service.save_settings(data)


@router.get("/notifications")
def inbox(service: Runner):
    with service.engine.connect() as db:
        unread = db.scalar(select(func.count()).select_from(notifications).where(
            notifications.c.read_at.is_(None),notifications.c.dismissed.is_(False)))
    return {"unread":unread,"items":service.rows(notifications,notifications.c.dismissed.is_(False))}


@router.post("/notifications/read-all")
def read_all(service: Runner):
    with service.engine.begin() as db:
        count = db.execute(update(notifications).where(notifications.c.read_at.is_(None)).values(read_at=now_utc())).rowcount
    return {"updated":count}


@router.patch("/notifications/{nid}")
def notification(service: Runner,nid: int,data: Read):
    values = {"read_at":now_utc() if data.read else None}
    if data.dismissed is not None:
        values["dismissed"] = data.dismissed
    with service.engine.begin() as db:
        if not db.execute(update(notifications).where(notifications.c.id==nid).values(**values)).rowcount:
            raise CandidateError("notification_not_found",404)
    return {"updated":True}

