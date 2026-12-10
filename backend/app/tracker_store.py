"""Transactional local application tracking."""
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, func, insert, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .candidate_store import CandidateError
from .discovery_policy import require_job_persistence
from .job_normalization import folded, now_utc
from .matching.domain import digest
from .schema_v1 import companies, jobs
from .schema_v2 import resumes
from .schema_v4 import drafts, versions
from .schema_v5 import applications, events, records, settings
from .tracker_models import (
    EMPLOYER, OPENING, OPTIONAL_SUBMISSION, TERMINAL, TRACKER_ZONE,
    ApplicationFields, Contact, Create, Edit, FollowUp, Material, Stage, TrackerSettings, Transition,
)

STATUS_EVENT = {
    "SHORTLISTED": "shortlisted", "APPLIED": "application_submitted",
    "APPLICATION_ACKNOWLEDGED": "employer_acknowledged", "ASSESSMENT": "assessment_invited",
    "INTERVIEW": "interview_entered", "OFFER": "offer_received",
    "REJECTED": "rejected", "WITHDRAWN": "withdrawn", "ACCEPTED": "accepted",
}
NEXT = {
    "SHORTLISTED": {"PREPARING", "APPLIED", "ON_HOLD", "WITHDRAWN"},
    "PREPARING": {"SHORTLISTED", "APPLIED", "ON_HOLD", "WITHDRAWN"},
    "APPLIED": EMPLOYER - {"ACCEPTED"} | {"ON_HOLD", "NO_RESPONSE", "WITHDRAWN"},
    "APPLICATION_ACKNOWLEDGED": {"ASSESSMENT", "INTERVIEW", "OFFER", "REJECTED", "ON_HOLD", "NO_RESPONSE", "WITHDRAWN"},
    "ASSESSMENT": {"INTERVIEW", "OFFER", "REJECTED", "ON_HOLD", "NO_RESPONSE", "WITHDRAWN"},
    "INTERVIEW": {"ASSESSMENT", "OFFER", "REJECTED", "ON_HOLD", "NO_RESPONSE", "WITHDRAWN"},
    "OFFER": {"ACCEPTED", "REJECTED", "WITHDRAWN", "ON_HOLD"},
    "ON_HOLD": OPENING | EMPLOYER | {"APPLIED", "NO_RESPONSE", "WITHDRAWN"},
    "NO_RESPONSE": EMPLOYER - {"ACCEPTED"} | {"ON_HOLD", "WITHDRAWN"},
}
FIELDS = set(ApplicationFields.model_fields) - {"company", "title", "source"}
ASSESSMENTS = {"online_assessment", "coding_test", "take_home"}


def identity(row: dict) -> str:
    if row.get("application_url"):
        parsed = urlsplit(row["application_url"])
        query = urlencode(sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                                 if not k.lower().startswith("utm_") and k.lower() not in {"ref", "source", "fbclid"}))
        return digest(["url", urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), query, ""))])
    return digest(["opening", *(folded(row.get(key)) for key in ("company", "title", "location"))])


class Tracker:
    def __init__(self, engine: Engine):
        self.engine = engine

    @contextmanager
    def write(self):
        with self.engine.begin() as db:
            db.exec_driver_sql("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def get(db, application_id: int) -> dict:
        row = db.execute(select(applications).where(applications.c.id == application_id)).mappings().one_or_none()
        if row is None:
            raise CandidateError("application_not_found", 404)
        return dict(row)

    @staticmethod
    def public(row: dict) -> dict:
        return {**row["details"], **{key: value for key, value in row.items() if key not in {"identity", "details"}},
                "allowed_statuses": sorted(NEXT.get(row["status"], set()))}

    @staticmethod
    def event(db, application_id: int, kind: str, *, notes=None, previous=None, status=None, day=None, refs=None):
        db.execute(insert(events).values(application_id=application_id, kind=kind, recorded_at=now_utc(),
                                         occurred_on=day, previous_status=previous, new_status=status,
                                         notes=notes, references=refs or {}))

    @staticmethod
    def material_resume(db, resume_id: int | None) -> dict | None:
        if resume_id is None:
            return None
        row = db.execute(select(resumes.c.id, resumes.c.name, resumes.c.version_label, resumes.c.sha256)
                         .where(resumes.c.id == resume_id)).mappings().one_or_none()
        if row is None:
            raise CandidateError("resume_not_found", 404)
        return {**row, "version": row["id"]}

    @staticmethod
    def duplicate(db, row: dict, excluding: int | None = None) -> int | None:
        predicates = [applications.c.identity == row["identity"]]
        if row.get("job_id"):
            predicates.append(applications.c.job_id == row["job_id"])
        query = select(applications.c.id).where(or_(*predicates))
        if excluding:
            query = query.where(applications.c.id != excluding)
        return db.scalar(query.order_by(applications.c.id).limit(1))

    @staticmethod
    def today(db) -> str:
        return datetime.now(timezone.utc).astimezone(ZoneInfo(Tracker.zone(db))).date().isoformat()

    @staticmethod
    def zone(db) -> str:
        return db.scalar(select(settings.c.timezone).where(settings.c.id == 1)) or TRACKER_ZONE

    def set_zone(self, request: TrackerSettings) -> dict:
        with self.write() as db:
            db.execute(sqlite_insert(settings).values(id=1, timezone=request.timezone)
                       .on_conflict_do_update(index_elements=[settings.c.id], set_={"timezone": request.timezone}))
        return request.model_dump()

    def ensure_submission(self, db, status: str, day: str | None, confirmed: bool, previous: str | None = None):
        if day and (status in OPENING or day > self.today(db)):
            raise CandidateError("invalid_application_date", 422)
        if day and day != previous and not confirmed:
            raise CandidateError("submission_confirmation_required", 422)
        if not day and status not in OPENING | OPTIONAL_SUBMISSION:
            raise CandidateError("application_date_required", 422)

    def prepare(self, db, request: Create, recommended: int | None = None) -> dict:
        catalog = None
        if request.job_id:
            listing = db.execute(select(jobs, companies.c.name.label("company")).select_from(
                jobs.outerjoin(companies, jobs.c.company_id == companies.c.id)
            ).where(jobs.c.id == request.job_id)).mappings().one_or_none()
            if not listing:
                raise CandidateError("job_not_found", 404)
            catalog = {key: listing[key] for key in (
                "id", "company", "title", "description", "original_location", "work_mode", "employment_type", "role_category",
                "application_url", "freehire_url", "catalog_source", "salary_min", "salary_max", "salary_currency", "salary_period",
            )}
            require_job_persistence(listing)
        base = request.model_dump(include=set(ApplicationFields.model_fields), exclude_unset=True)
        require_job_persistence(base)
        if catalog:
            defaults = {key: catalog[key] for key in ("company", "title", "work_mode", "employment_type", "role_category")}
            defaults["description"] = (catalog["description"] or "")[:20000] or None
            defaults["location"] = catalog["original_location"]
            for candidate_url in (catalog["application_url"], catalog["freehire_url"]):
                if candidate_url:
                    try:
                        defaults["application_url"] = ApplicationFields(application_url=candidate_url).application_url
                        break
                    except ValueError:
                        continue
            defaults["source"] = catalog["catalog_source"] or "Freehire"
            pay = "–".join(str(catalog[key]) for key in ("salary_min", "salary_max") if catalog[key] is not None)
            if pay:
                defaults["compensation"] = " ".join(str(value) for value in
                    (catalog["salary_currency"], pay, catalog["salary_period"]) if value)
            base = {**defaults, **base}
        if not all(base.get(key) for key in ("company", "title", "source")):
            raise CandidateError("company_title_and_source_required", 422)
        self.ensure_submission(db, request.status, request.application_date, request.confirm_submission)
        resume = self.material_resume(db, request.resume_id or recommended)
        details = {"priority": "normal", **{key: value for key, value in base.items() if key in FIELDS}}
        return {
            **{key: base[key] for key in ("company", "title", "source")}, "status": request.status,
            "application_date": request.application_date, "job_id": request.job_id, "resume_snapshot": resume,
            "job_snapshot": catalog, "identity": identity(base), "details": details,
        }

    def create_in(self, db, values, allow_duplicate: bool = False):
        require_job_persistence(values)
        if self.duplicate(db, values) and not allow_duplicate:
            raise CandidateError("possible_duplicate_application", 409)
        stamp = now_utc()
        if values["application_date"]:
            values["details"]["submission_snapshot"] = self.submission_snapshot(db, values)
        app_id = db.scalar(insert(applications).values(**values, created_at=stamp, updated_at=stamp).returning(applications.c.id))
        self.event(db, app_id, "created", status=values["status"])
        if values["resume_snapshot"]:
            self.event(db, app_id, "resume_selected", refs=values["resume_snapshot"])
        if values["application_date"]:
            self.event(db, app_id, "application_submitted", status="APPLIED", day=values["application_date"],
                       refs=values["details"]["submission_snapshot"])
        kind = STATUS_EVENT.get(values["status"])
        if kind and kind != "application_submitted":
            self.event(db, app_id, kind, status=values["status"])
        return self.public(self.get(db, app_id))

    @staticmethod
    def submission_snapshot(db, values: dict) -> dict:
        require_job_persistence(values)
        linked = []
        if values.get("id"):
            payloads = db.scalars(select(records.c.payload).where(
                records.c.application_id == values["id"], records.c.kind == "material").order_by(records.c.id))
            linked = [{key: item[key] for key in ("draft_id", "version")} for item in payloads]
        return {**{key: values[key] for key in ("company", "title", "resume_snapshot", "source")},
                **{key: values["details"].get(key) for key in (
                    "application_url", "location", "description", "work_mode", "employment_type", "compensation",
                )}, "application_date": values["application_date"], "draft_versions": linked}

    def create(self, request: Create, recommended: int | None = None):
        with self.write() as db:
            return self.create_in(db, self.prepare(db, request, recommended), request.allow_duplicate)

    def current(self, application_id):
        with self.engine.connect() as db:
            row = self.get(db, application_id)
            children = [dict(item) for item in db.execute(select(records).where(
                records.c.application_id == application_id).order_by(records.c.id.desc())).mappings()]
        followups = [item["payload"] for item in children if item["kind"] == "followup"]
        last = max((item["completed_on"] for item in followups
                    if item["status"] == "completed" and item["completed_on"]), default=None)
        next_due = min((item["due"] for item in followups if item["status"] == "pending"), default=None)
        return {**self.public(row), "records": children, "last_follow_up_date": last, "next_follow_up_date": next_due}

    def list(self, *, limit=30, offset=0, q=None, status=None, source=None, priority=None, archived=False, sort="recent"):
        query = select(applications).where(applications.c.archived == archived)
        for column, value in ((applications.c.status, status), (applications.c.source, source),
                              (applications.c.details["priority"].as_string(), priority)):
            if value:
                query = query.where(func.lower(column) == value.casefold())
        if q:
            query = query.where(or_(*(func.lower(column).contains(q.casefold(), autoescape=True) for column in
                                      (applications.c.company, applications.c.title, applications.c.source))))
        order = {"recent": applications.c.updated_at.desc(), "company": func.lower(applications.c.company),
                 "submitted": applications.c.application_date.desc()}[sort]
        with self.engine.connect() as db:
            filtered = query.subquery()
            counts = dict(db.execute(select(filtered.c.status,func.count()).group_by(filtered.c.status)).all())
            total = sum(counts.values())
            rows = db.execute(query.order_by(order, applications.c.id.desc()).limit(limit).offset(offset)).mappings()
            return {"items": [self.public(dict(row)) for row in rows], "total": total, "limit": limit, "offset": offset, "status_counts": counts}

    def edit(self, app_id: int, request: Edit):
        with self.write() as db:
            row = self.get(db, app_id)
            self.check_revision(row, request.revision)
            changed = request.model_dump(exclude_unset=True, exclude={"revision", "resume_id", "allow_duplicate"})
            direct = {key: changed[key] for key in ("company", "title", "source", "archived") if key in changed}
            if any(value is None for value in direct.values()) or ("priority" in changed and changed["priority"] is None):
                raise CandidateError("required_application_field", 422)
            details = {**row["details"], **{key: value for key, value in changed.items() if key in FIELDS}}
            require_job_persistence(row, changed, details)
            key = identity({**row, **direct, **details})
            if key != row["identity"] and self.duplicate(db, {"identity": key}, app_id) and not request.allow_duplicate:
                raise CandidateError("possible_duplicate_application", 409)
            values = {"details": details, "identity": key, **direct}
            if "resume_id" in request.model_fields_set:
                selection = self.material_resume(db, request.resume_id)
                if selection != row["resume_snapshot"]:
                    self.event(db, app_id, "resume_selected", refs=selection)
                    values["resume_snapshot"] = selection
            if "archived" in direct and direct["archived"] != row["archived"]:
                self.event(db, app_id, "archived" if direct["archived"] else "restored")
            if "notes" in changed and changed["notes"] != row["details"].get("notes"):
                self.event(db, app_id, "notes_updated", notes=changed["notes"])
            return self.save(db, row, values)

    @staticmethod
    def check_revision(row, revision):
        if row["revision"] != revision:
            raise CandidateError("application_revision_conflict", 409)

    def save(self, db, row, values):
        db.execute(update(applications).where(applications.c.id == row["id"]).values(
            **values, updated_at=now_utc(), revision=row["revision"] + 1))
        return self.public(self.get(db, row["id"]))

    def transition(self, app_id: int, request: Transition):
        with self.write() as db:
            row = self.get(db, app_id)
            self.check_revision(row, request.revision)
            previous = row["status"]
            if not request.correction and request.status not in NEXT.get(previous, set()):
                raise CandidateError("invalid_application_transition", 409)
            if request.occurred_on and request.occurred_on > self.today(db):
                raise CandidateError("invalid_event_date", 422)
            date = None if request.clear_submission else (request.application_date or row["application_date"])
            if row["application_date"] and date != row["application_date"] and not request.correction:
                raise CandidateError("application_date_change_requires_correction", 422)
            if date and request.occurred_on and request.occurred_on < date:
                raise CandidateError("event_precedes_application_date", 422)
            self.ensure_submission(db, request.status, date, request.confirm_submission, row["application_date"])
            details = dict(row["details"])
            if not date:
                details.pop("submission_snapshot", None)
            if date and date != row["application_date"]:
                snapshot = self.submission_snapshot(db, {**row, "application_date": date})
                if old := details.get("submission_snapshot"):
                    snapshot = {**old, "application_date": date}
                details["submission_snapshot"] = snapshot
                self.event(db, app_id, "application_submitted" if not row["application_date"] else "submission_date_corrected",
                           status="APPLIED", day=date, refs=snapshot)
            kind = "correction" if request.correction else STATUS_EVENT.get(request.status, "status_changed")
            if kind == "application_submitted":
                kind = "status_changed"
            self.event(db, app_id, kind, notes=request.notes, previous=previous, status=request.status,
                       day=request.occurred_on, refs={"cleared_submission": request.clear_submission} if request.correction else None)
            return self.save(db, row, {"status": request.status, "application_date": date, "details": details})

    def timeline(self, app_id: int, limit: int, offset: int):
        with self.engine.connect() as db:
            self.get(db, app_id)
            query = select(events).where(events.c.application_id == app_id)
            total = db.scalar(select(func.count()).select_from(query.subquery()))
            items = [dict(row) for row in db.execute(query.order_by(events.c.id.desc()).limit(limit).offset(offset)).mappings()]
            return {"items": items, "total": total, "limit": limit, "offset": offset}

    def note(self, app_id: int, text: str):
        with self.write() as db:
            row = self.get(db, app_id)
            self.event(db, app_id, "note_added", notes=text)
            return self.save(db, row, {})

    def record(self, app_id: int, kind: str, request: Stage | FollowUp | Contact | Material, record_id: int | None = None):
        with self.write() as db:
            app = self.get(db, app_id)
            item = request.model_dump()
            previous = None
            label = kind + "_added" if record_id is None else kind + "_updated"
            if kind == "material":
                row = db.execute(select(drafts.c.job_id, versions.c.settings, versions.c.text, versions.c.resume_version)
                    .join(versions).where(versions.c.draft_id == request.draft_id, versions.c.version == request.version)
                ).mappings().one_or_none()
                if row is None or row["job_id"] != app["job_id"]:
                    raise CandidateError("draft_not_linked_to_this_job", 422)
                existing = db.scalar(select(records.c.id).where(
                    records.c.application_id == app_id, records.c.kind == "material",
                    records.c.payload["draft_id"].as_integer() == request.draft_id,
                    records.c.payload["version"].as_integer() == request.version))
                if existing:
                    raise CandidateError("draft_version_already_linked", 409)
                item.update(material=row["settings"]["material"], text=row["text"],
                            resume_id=row["settings"]["resume_id"], resume_version=row["resume_version"])
                label = "draft_linked"
            if kind == "stage" and not item.get("timezone"):
                item["timezone"] = self.zone(db)
            stamp = now_utc()
            if record_id:
                previous = db.execute(select(records.c.payload).where(
                    records.c.id == record_id, records.c.application_id == app_id, records.c.kind == kind
                )).scalar_one_or_none()
                if previous is None:
                    raise CandidateError("application_record_not_found", 404)
                db.execute(update(records).where(records.c.id == record_id).values(payload=item, updated_at=stamp))
            else:
                record_id = db.scalar(insert(records).values(application_id=app_id, kind=kind, payload=item,
                                                             created_at=stamp, updated_at=stamp).returning(records.c.id))
            refs = {"record_id": record_id}
            occurred = None
            if kind == "stage":
                refs.update(stage_kind=item["kind"], name=item["name"])
                if item["status"] == "completed" and (not previous or previous["status"] != "completed"):
                    label = "assessment_submitted" if item["kind"] in ASSESSMENTS else "interview_completed" if item["kind"] != "other" else "stage_completed"
                    occurred = (datetime.fromisoformat(item["completed_at"]).astimezone(ZoneInfo(self.zone(db))).date().isoformat()
                                if item["completed_at"] else None)
                elif item["start"] and (not previous or previous.get("start") != item["start"]):
                    label = "assessment_scheduled" if item["kind"] in ASSESSMENTS else "interview_scheduled" if item["kind"] != "other" else "stage_scheduled"
            if kind == "followup" and item["status"] == "completed" and (not previous or previous["status"] != "completed"):
                label, occurred = "followup_completed", item["completed_on"]
            if kind == "material":
                refs.update(draft_id=item["draft_id"], version=item["version"])
            self.event(db, app_id, label, refs=refs, day=occurred)
            self.save(db, app, {})
            return {"id": record_id, "kind": kind, "payload": item}
