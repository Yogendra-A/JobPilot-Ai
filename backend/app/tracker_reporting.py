"""Dates, task queues, analytics and explicit CSV transfers."""
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select

from .candidate_store import CandidateError
from .discovery_policy import RestrictedPersistence, require_job_persistence
from .matching.domain import digest
from .schema_v5 import applications, events, records
from .tracker_models import EMPLOYER, OPENING, TERMINAL, Create
from .tracker_store import ASSESSMENTS, STATUS_EVENT, Tracker

CSV_COLUMNS = (
    "company", "title", "source", "status", "application_date", "location", "application_url", "description", "notes",
    "work_mode", "employment_type", "role_category", "compensation", "application_deadline", "next_action",
    "next_action_deadline", "priority",
)
CSV_REQUIRED = {"company", "title", "source"}
RESPONSE_EVENTS = {STATUS_EVENT[key] for key in EMPLOYER}
INTERVIEW_EVENTS = {"interview_entered", "interview_scheduled", "interview_completed"}


def queue(rows: list[dict], children: list[dict], responding: set, zone: ZoneInfo, now: datetime) -> list[dict]:
    tasks = []
    active = {row["id"]: row for row in rows if not row["archived"] and row["status"] not in TERMINAL}

    def add(row, kind, name, due=None, record_id=None, priority=None, display_zone=None):
        due_zone = ZoneInfo(display_zone) if display_zone else zone
        date_only = bool(due and len(due) == 10)
        timestamp = (datetime.fromisoformat(due + "T23:59:59").replace(tzinfo=due_zone)
                     if date_only else datetime.fromisoformat(due) if due else None)
        overdue = (due < now.astimezone(due_zone).date().isoformat()) if date_only else bool(timestamp and timestamp < now)
        tasks.append({"application_id": row["id"], "company": row["company"], "title": row["title"],
                      "kind": kind, "name": name, "due": due, "overdue": overdue,
                      "priority": priority or row["details"].get("priority", "normal"),
                      "record_id": record_id, "timezone": display_zone or zone.key, "_sort": timestamp.astimezone(timezone.utc).timestamp() if timestamp else None})

    for row in active.values():
        values = row["details"]
        if values.get("application_deadline") and not row["application_date"]:
            add(row, "deadline", "Application deadline", values["application_deadline"])
        if values.get("next_action_deadline") or values.get("next_action"):
            add(row, "deadline", values.get("next_action") or "Next action", values.get("next_action_deadline"))
        if row["application_date"] and row["id"] not in responding:
            add(row, "awaiting_response", "Awaiting recorded employer response")
    for record in children:
        row = active.get(record["application_id"])
        if row is None:
            continue
        payload = record["payload"]
        if payload.get("status") not in {"pending", "scheduled"}:
            continue
        if record["kind"] == "followup":
            add(row, "followup", payload["purpose"], payload["due"], record["id"], payload["priority"])
        elif record["kind"] == "stage":
            kind = "assessment" if payload["kind"] in ASSESSMENTS else "deadline" if payload["kind"] == "other" else "interview"
            due = (payload["deadline"] or payload["start"]) if kind == "assessment" else (payload["start"] or payload["deadline"])
            add(row, kind, payload["name"], due, record["id"], display_zone=payload["timezone"])
    tasks.sort(key=lambda item: (not item["overdue"], item["_sort"] is None, item["_sort"] or "",
                                 item["priority"] != "high", item["application_id"], item["record_id"] or 0))
    for task in tasks:
        task.pop("_sort")
    return tasks


def reporting(store: Tracker, now: datetime | None = None) -> tuple[dict, list[dict]]:
    now = now or datetime.now(timezone.utc)
    with store.engine.connect() as db:
        zone = ZoneInfo(store.zone(db))
        rows = [dict(row) for row in db.execute(select(applications)).mappings()]
        children = [dict(row) for row in db.execute(select(records).where(records.c.kind.in_(("stage", "followup")))).mappings()]
        history = [dict(row) for row in db.execute(select(events).order_by(events.c.id)).mappings()]
    submitted = {row["id"]: row for row in rows if row["application_date"]}
    grouped = defaultdict(list)
    for event in history:
        if event["application_id"] in submitted:
            grouped[event["application_id"]].append(event)
    responding = set()
    interviews = set()
    offers = set()
    response_days = []
    for app_id, listed in grouped.items():
        anchor = max((event["id"] for event in listed if event["kind"] == "application_submitted"), default=0)
        live = [event for event in listed if event["id"] > anchor]
        # A correction invalidates the preceding event corresponding to the mistakenly recorded status.
        corrected = set()
        for event in live:
            if event["kind"] == "correction":
                wrong = STATUS_EVENT.get(event["previous_status"])
                if wrong and event["new_status"] != event["previous_status"]:
                    prior = next((item for item in reversed(live) if item["id"] < event["id"] and item["kind"] == wrong
                                  and item["id"] not in corrected), None)
                    if prior:
                        corrected.add(prior["id"])
        live = [event for event in live if event["id"] not in corrected]
        # A manually recorded employer status can be evidence even when the exact date is unknown.
        response = [event for event in live if event["kind"] in RESPONSE_EVENTS | INTERVIEW_EVENTS
                    or event["kind"] in {"assessment_scheduled", "assessment_submitted"}]
        if response:
            responding.add(app_id)
            dated = [event["occurred_on"] for event in response if event["occurred_on"]]
            if dated:
                days = (date.fromisoformat(min(dated)) - date.fromisoformat(submitted[app_id]["application_date"])).days
                if days >= 0:
                    response_days.append(days)
        if any(event["kind"] in INTERVIEW_EVENTS for event in live):
            interviews.add(app_id)
        if any(event["kind"] in {"offer_received", "accepted"} for event in live):
            offers.add(app_id)
    tasks = queue(rows, children, responding, zone, now)
    weekly, monthly = Counter(), Counter()
    by_source, by_role, by_location = Counter(), Counter(), Counter()
    for row in submitted.values():
        day = date.fromisoformat(row["application_date"])
        weekly[(day - timedelta(days=day.weekday())).isoformat()] += 1
        monthly[row["application_date"][:7]] += 1
        by_source[row["source"]] += 1
        by_role[row["details"].get("role_category") or "Unspecified"] += 1
        by_location[row["details"].get("location") or "Unspecified"] += 1
    denominator = len(submitted)
    future = [row for row in tasks if row["due"] and not row["overdue"]]
    return ({
        "timezone": zone.key, "submitted": denominator, "preparing": sum(not r["archived"] and r["status"] == "PREPARING" for r in rows),
        "active": sum(not r["archived"] and r["status"] in {"APPLIED", "APPLICATION_ACKNOWLEDGED", "ASSESSMENT", "INTERVIEW", "OFFER"} for r in rows),
        "assessments_pending": sum(task["kind"] == "assessment" for task in tasks),
        "interviews_scheduled": sum(task["kind"] == "interview" and len(task["due"]) > 10 for task in future),
        "offers": len(offers), "rejections": sum(row["status"] == "REJECTED" for row in submitted.values()),
        "upcoming_deadlines": len(future), "overdue_followups": sum(task["kind"] == "followup" and task["overdue"] for task in tasks),
        "by_week": dict(sorted(weekly.items())), "by_month": dict(sorted(monthly.items())),
        "by_source": dict(by_source), "by_role": dict(by_role), "by_location": dict(by_location),
        "response": {"count": len(responding), "uncaptured": denominator - len(responding),
                     "denominator": denominator, "rate": len(responding) / denominator if denominator >= 5 else None},
        "interview": {"count": len(interviews), "denominator": denominator,
                      "rate": len(interviews) / denominator if denominator >= 5 else None},
        "response_time": {"samples": len(response_days),
                          "average_days": round(sum(response_days) / len(response_days), 1) if len(response_days) >= 3 else None},
    }, tasks)


def formula(text: str) -> bool:
    return bool(text and (text[0] in "\t\r\n" or text.lstrip().startswith(("=", "+", "-", "@"))))


def unshield(value: str) -> str:
    return value[1:] if value.startswith("'") and formula(value[1:]) else value


def csv_export(store: Tracker) -> str:
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    with store.engine.connect() as db:
        for row in db.execute(select(applications).order_by(applications.c.id)).mappings():
            data = store.public(dict(row))
            values = {key: str(data.get(key) or "") for key in CSV_COLUMNS}
            writer.writerow({key: "'" + value if formula(value) else value for key, value in values.items()})
    return "\ufeff" + output.getvalue()


def csv_plan(store: Tracker, db, content: str):
    plan, accepted, seen = [], [], set()
    with StringIO(content.removeprefix("\ufeff"), newline="") as source:
        reader = csv.DictReader(source, strict=True)
        try:
            headers = reader.fieldnames or []
            if not CSV_REQUIRED <= set(headers) or set(headers) - set(CSV_COLUMNS) or len(headers) != len(set(headers)):
                raise CandidateError("invalid_csv_headers", 422)
            for row_number, row in enumerate(reader, 2):
                if row_number > 501:
                    raise CandidateError("csv_row_limit_exceeded", 422)
                if not row or None in row or any(value is None for value in row.values()):
                    plan.append({"row": row_number, "state": "invalid", "error": "Column count does not match headers."})
                    continue
                values = {k: unshield(v) for k, v in row.items() if v.strip()}
                try:
                    require_job_persistence(values)
                    data = store.prepare(db, Create.model_validate(values | {"confirm_submission": True}))
                except RestrictedPersistence as exc:
                    plan.append({"row": row_number, "state": "invalid", "error": exc.message, "code": exc.code})
                    continue
                except ValidationError as exc:
                    fields = ", ".join(".".join(map(str, item["loc"])) for item in exc.errors(include_input=False))
                    plan.append({"row": row_number, "state": "invalid", "error": "Check " + fields})
                    continue
                except CandidateError as exc:
                    plan.append({"row": row_number, "state": "invalid", "error": exc.code})
                    continue
                duplicate = store.duplicate(db, data)
                entry = {"row": row_number, "company": data["company"], "title": data["title"], "status": data["status"],
                         "application_date": data["application_date"]}
                if duplicate or data["identity"] in seen:
                    plan.append({**entry, "state": "duplicate", "existing_id": duplicate})
                else:
                    plan.append({**entry, "state": "ready"})
                    seen.add(data["identity"])
                    accepted.append(data)
        except csv.Error:
            raise CandidateError("invalid_csv_format", 422) from None
    return {"preview_id": digest([content, plan]), "rows": plan, "ready": len(accepted),
            "submissions": sum(bool(item["application_date"]) for item in accepted)}, accepted
