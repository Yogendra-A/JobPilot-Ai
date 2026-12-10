"""Loopback-only application tracking and offline CSV transfers."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from .candidate_api import PrivateRoute, Store
from .candidate_store import CandidateError
from .discovery_policy import RestrictedPersistence
from .jobs_api import PageLimit, PageOffset, Repository
from .matching.store import MatchStore
from .tracker_models import CSVConfirm, CSVInput, Contact, Create, Edit, FollowUp, Material, Note, Priority, Stage, Status, TrackerSettings, Transition
from .tracker_reporting import csv_export, csv_plan, reporting
from .tracker_store import Tracker

router = APIRouter(prefix="/api/applications", route_class=PrivateRoute)


def get_tracker(repository: Repository) -> Tracker:
    return Tracker(repository.engine)


Pipeline = Annotated[Tracker, Depends(get_tracker)]


@router.get("")
def applications(tracker: Pipeline, limit: PageLimit = 30, offset: PageOffset = 0,
                 q: Annotated[str | None, Query(max_length=200)] = None,
                 source: Annotated[str | None, Query(max_length=200)] = None,
                 status: Status | None = None, priority: Priority | None = None,
                 archived: bool = False, sort: Literal["recent", "company", "submitted"] = "recent"):
    return tracker.list(limit=limit, offset=offset, q=q, source=source, status=status,
                        priority=priority, archived=archived, sort=sort)


@router.post("", status_code=201)
def create(tracker: Pipeline, candidate: Store, request: Create):
    recommended = None
    if request.job_id and "resume_id" not in request.model_fields_set:
        try:
            result = MatchStore(candidate).current(request.job_id)
            if not result["stale"]:
                recommended = result["recommended_resume_id"]
        except CandidateError as exc:
            if exc.code != "assessment_not_found":
                raise
    return tracker.create(request, recommended)


@router.get("/stats")
def stats(tracker: Pipeline):
    return reporting(tracker)[0]


@router.get("/tasks")
def tasks(tracker: Pipeline, limit: PageLimit = 30, offset: PageOffset = 0,
          kind: Literal["assessment","interview","deadline","followup","awaiting_response"] | None = None,
          overdue: bool | None = None):
    _, values = reporting(tracker)
    filtered = [row for row in values if (kind is None or row["kind"] == kind)
                and (overdue is None or row["overdue"] == overdue)]
    return {"items": filtered[offset:offset + limit], "total": len(filtered), "limit": limit, "offset": offset}


@router.get("/settings")
def settings(tracker: Pipeline):
    with tracker.engine.connect() as db:
        return {"timezone": tracker.zone(db)}


@router.patch("/settings")
def set_settings(tracker: Pipeline, request: TrackerSettings):
    return tracker.set_zone(request)


@router.get("/export")
def export(tracker: Pipeline):
    return Response(csv_export(tracker), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="jobpilot-applications.csv"'})


@router.post("/import/preview")
def preview(tracker: Pipeline, request: CSVInput):
    with tracker.engine.connect() as db:
        return csv_plan(tracker, db, request.csv)[0]


@router.post("/import/confirm", status_code=201)
def import_confirm(tracker: Pipeline, request: CSVConfirm):
    with tracker.write() as db:
        plan, values = csv_plan(tracker, db, request.csv)
        if plan["preview_id"] != request.preview_id:
            raise CandidateError("csv_preview_changed", 409)
        for row in plan["rows"]:
            if row.get("code") == "restricted_provider_persistence":
                raise RestrictedPersistence(row["error"])
        if plan["submissions"] and not request.confirm_submissions:
            raise CandidateError("submission_confirmation_required", 422)
        ids = [tracker.create_in(db, row)["id"] for row in values]
        return {"created": len(ids), "application_ids": ids}


@router.get("/{application_id}")
def detail(tracker: Pipeline, application_id: int):
    return tracker.current(application_id)


@router.patch("/{application_id}")
def edit(tracker: Pipeline, application_id: int, request: Edit):
    return tracker.edit(application_id, request)


@router.post("/{application_id}/transition")
def transition(tracker: Pipeline, application_id: int, request: Transition):
    return tracker.transition(application_id, request)


@router.get("/{application_id}/timeline")
def timeline(tracker: Pipeline, application_id: int, limit: PageLimit = 30, offset: PageOffset = 0):
    return tracker.timeline(application_id, limit, offset)


@router.post("/{application_id}/notes")
def note(tracker: Pipeline, application_id: int, request: Note):
    return tracker.note(application_id, request.notes)


@router.post("/{application_id}/stages", status_code=201)
def stage(tracker: Pipeline, application_id: int, request: Stage):
    return tracker.record(application_id, "stage", request)


@router.patch("/{application_id}/stages/{record_id}")
def edit_stage(tracker: Pipeline, application_id: int, record_id: int, request: Stage):
    return tracker.record(application_id, "stage", request, record_id)


@router.post("/{application_id}/followups", status_code=201)
def followup(tracker: Pipeline, application_id: int, request: FollowUp):
    return tracker.record(application_id, "followup", request)


@router.patch("/{application_id}/followups/{record_id}")
def edit_followup(tracker: Pipeline, application_id: int, record_id: int, request: FollowUp):
    return tracker.record(application_id, "followup", request, record_id)


@router.post("/{application_id}/contacts", status_code=201)
def contact(tracker: Pipeline, application_id: int, request: Contact):
    return tracker.record(application_id, "contact", request)


@router.patch("/{application_id}/contacts/{record_id}")
def edit_contact(tracker: Pipeline, application_id: int, record_id: int, request: Contact):
    return tracker.record(application_id, "contact", request, record_id)


@router.post("/{application_id}/materials", status_code=201)
def material(tracker: Pipeline, application_id: int, request: Material):
    return tracker.record(application_id, "material", request)
