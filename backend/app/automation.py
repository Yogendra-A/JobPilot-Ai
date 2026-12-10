"""Shared local automation runner for the API, scheduler and CLI."""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, model_validator
from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .candidate_store import CandidateStore, stored_search_preferences
from .config import PROJECT_ROOT, get_settings
from .database import IngestionBusy, ingestion_lock
from .discovery_policy import Provider, require_capability
from .ingestion import configured_ingestion, execute_ingestion
from .job_normalization import now_utc
from .matching.store import MatchStore
from .mcp.freehire_search import SearchSession, make_client
from .schema_v1 import jobs
from .schema_v7 import notifications, preferences, runs, schedules
from .tracker_models import Input, Zone
from .tracker_reporting import reporting
from .tracker_store import Tracker

Kind = Literal["discovery", "deadlines", "followups", "weekly"]


class Definition(Input):
    name: str = Field(min_length=1, max_length=120)
    kind: Kind
    timezone: Zone = "Asia/Kolkata"
    times: list[str] = Field(min_length=1, max_length=12)
    weekdays: list[int] = Field(default_factory=lambda: list(range(7)), min_length=1, max_length=7)
    catch_up: bool = True
    enabled: bool = False

    @model_validator(mode="after")
    def validate_slots(self):
        for time in self.times:
            if datetime.strptime(time, "%H:%M").strftime("%H:%M") != time:
                raise ValueError("Use HH:MM.")
        if any(day not in range(7) for day in self.weekdays):
            raise ValueError("Weekdays use Monday=0 through Sunday=6.")
        return self


class NotificationSettings(Input):
    threshold: int = Field(70, ge=0, le=100)
    recommendations: bool = True
    manual_review: bool = False
    reminders: bool = True
    overdue: bool = True
    date_only: bool = True
    lead_hours: list[int] = Field(default_factory=lambda: [24, 2], max_length=10)

    @model_validator(mode="after")
    def validate_hours(self):
        if any(not 1 <= hour <= 168 for hour in self.lead_hours):
            raise ValueError("Reminder hours must be between 1 and 168.")
        return self


PRESETS = [
    Definition(name="Job discovery", kind="discovery", times=["08:00","13:00","18:00"]),
    Definition(name="Deadline reminders", kind="deadlines", times=["09:00"]),
    Definition(name="Follow-up reminders", kind="followups", times=["19:00"]),
    Definition(name="Weekly summary", kind="weekly", times=["19:00"], weekdays=[6]),
]


def utc(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def next_slot(definition: Definition, after: datetime) -> datetime:
    zone = ZoneInfo(definition.timezone)
    first = after.astimezone(zone).date()
    for offset in range(15):
        day = first + timedelta(days=offset)
        if day.weekday() not in definition.weekdays:
            continue
        for clock in sorted(set(definition.times)):
            naive = datetime.fromisoformat(f"{day}T{clock}")
            target = naive.replace(tzinfo=zone).astimezone(timezone.utc)
            if target.astimezone(zone).replace(tzinfo=None) == naive and target > after:
                return target
    raise ValueError("No valid slot in the next fifteen days.")


def reminder_bucket(task, now, settings):
    due = task["due"]
    if not due:
        return None
    if task["overdue"]:
        return "overdue" if settings.overdue else None
    if len(due) == 10:
        return "today" if settings.date_only and now.astimezone(ZoneInfo(task["timezone"])).date().isoformat() == due else None
    hours = (datetime.fromisoformat(due) - now).total_seconds() / 3600
    eligible = [lead for lead in settings.lead_hours if hours <= lead]
    return str(min(eligible)) + "h" if eligible else None


def eligible(item, score):
    return (not item["stale"] and item["vacancy_status"] == "open" and item["eligibility"] == "ELIGIBLE"
            and item["disposition"] == "PRIORITIZE" and item["preference_suitability"] == "ALIGNED"
            and item["overall_score"] is not None and item["overall_score"] >= score)


class Automation:
    def __init__(self, repository, candidate=None):
        self.repo = repository
        self.engine = repository.engine
        self.path = Path(self.engine.url.database)
        self.candidate = candidate or CandidateStore(self.engine, PROJECT_ROOT / "data/resumes", PROJECT_ROOT / "cache/temp")

    def rows(self, table, *conditions, limit=100):
        with self.engine.connect() as db:
            return [dict(row) for row in db.execute(select(table).where(*conditions).order_by(table.c.id.desc()).limit(limit)).mappings()]

    def settings(self):
        rows = self.rows(preferences, limit=1)
        return NotificationSettings.model_validate(rows[0]["settings"]) if rows else NotificationSettings()

    def save_settings(self, data):
        with self.engine.begin() as db:
            db.execute(sqlite_insert(preferences).values(id=1, settings=data.model_dump()).on_conflict_do_update(
                index_elements=[preferences.c.id], set_={"settings":data.model_dump()}))
        return data

    def save_schedule(self, data, schedule_id=None, now=None):
        now = now or datetime.now(timezone.utc)
        values = dict(name=data.name, enabled=data.enabled, definition=data.model_dump(),
                      next_at=utc(next_slot(data, now)) if data.enabled else None, updated_at=utc(now))
        with self.engine.begin() as db:
            if schedule_id:
                statement = update(schedules).where(schedules.c.id == schedule_id)
            else:
                statement = insert(schedules)
                values["created_at"] = utc(now)
            return dict(db.execute(statement.values(**values).returning(schedules)).mappings().one())

    def notify(self, db, run_id, key, kind, title, message, target=None):
        return db.execute(sqlite_insert(notifications).values(run_id=run_id, key=key, kind=kind,
            title=title, message=message, target=target, created_at=now_utc()).on_conflict_do_nothing()).rowcount

    async def discover(self, run_id, bounded):
        shared = stored_search_preferences(self.engine)
        overrides = {"page_size":2,"max_pages":1} if bounded else {}
        config = configured_ingestion(shared, **overrides)
        settings = get_settings()
        with ingestion_lock(self.path):
            search_id = self.repo.start_run(config.model_dump(), "queued")
            self.checkpoint(run_id, {"search_id":search_id})
            session = SearchSession(make_client(settings), config.detail_concurrency)
            search = await execute_ingestion(self.repo, session, config, search_id)
        summary = {key: search[key] for key in ("status","retrieved","inserted","updated","failed",
                   "request_failures","ignored_params","capped","error_summary")}
        result = {"search_id":search_id, "search":summary, "evaluated":0, "recommendations":[], "review":0, "skipped":0}
        self.checkpoint(run_id, result)
        if search["status"] == "failed":
            return result
        assessment = await asyncio.to_thread(self.evaluate)
        return result | assessment

    def checkpoint(self, run_id, result):
        with self.engine.begin() as db:
            db.execute(update(runs).where(runs.c.id == run_id).values(result=result))

    def evaluate(self):
        match = MatchStore(self.candidate)
        with self.engine.connect() as db:
            listings = [dict(row) for row in db.execute(match._jobs().order_by(jobs.c.id)).mappings()]
        before = {row["job_id"]:row for row in match._latest(listings)}
        targets = [row["id"] for row in listings if row["id"] not in before or before[row["id"]]["stale"]]
        result = match.run(targets[:200]) if targets else {"evaluated":0,"run_id":None}
        settings = self.settings()
        current = match._latest(listings, detail=True)
        listings_by_id = {row["id"]:row for row in listings}
        selected = []
        review = []
        for item in current:
            if item["stale"] or item["job_id"] not in targets:
                continue
            job = listings_by_id[item["job_id"]]
            summary = {key:item[key] for key in ("job_id","title","company","location","overall_score","recommended_resume_id")}
            summary.update(posted_at=job["posted_at"], employment_type=job["employment_type"],
                           application_url=job["application_url"], warnings=item["assessment"]["vacancy"]["warnings"],
                           eligibility=item["eligibility"], explanation=item["assessment"].get("hard_failures", []) or item["assessment"].get("uncertain_requirements", []), description_hash=item["versions"]["job_description_hash"])
            if eligible(item, settings.threshold):
                selected.append(summary)
            if item["disposition"] == "REVIEW":
                review.append(summary)
        selected.sort(key=lambda row: -(row["overall_score"] or 0))
        return {"matching_id":result["run_id"],"evaluated":result["evaluated"],
                "recommendations":selected,"review":len(review),"review_jobs":review,
                "skipped":sum(item["disposition"]=="SKIP" and not item["stale"] and item["job_id"] in targets for item in current),
                "matching_capped":len(targets)>200}

    def tracker_result(self, kind, now):
        stats, tasks = reporting(Tracker(self.engine), now)
        if kind == "weekly":
            from .schema_v5 import applications, events
            local = now.astimezone(ZoneInfo(stats["timezone"]))
            start = (local.date() - timedelta(days=6)).isoformat()
            with self.engine.connect() as db:
                submitted = db.scalar(select(func.count()).select_from(applications).where(applications.c.application_date >= start))
                activity = dict(db.execute(select(events.c.kind, func.count()).where(
                    func.coalesce(events.c.occurred_on,func.substr(events.c.recorded_at,1,10)) >= start
                ).group_by(events.c.kind)).all())
                discovered = db.scalar(select(func.count()).select_from(jobs).where(jobs.c.discovered_at >= start))
                from .schema_v3 import match_assessments
                recommended = db.scalar(select(func.count(func.distinct(match_assessments.c.job_id))).where(
                    match_assessments.c.evaluated_at >= start, match_assessments.c.eligibility == "ELIGIBLE",
                    match_assessments.c.disposition == "PRIORITIZE"))
            return {"summary_start":start,"submitted":submitted,"jobs_discovered":discovered,"eligible_recommendations":recommended,
                    "recorded_activity":activity,"tasks":tasks[:30],"all_time_conversion":{
                        key:stats[key] for key in ("response","interview","response_time")}}
        category = {"followup"} if kind == "followups" else {"deadline","interview","assessment"}
        return {"tasks":[task for task in tasks if task["kind"] in category]}

    def publish(self, db, run_id, kind, result, now):
        enabled = self.settings()
        count = 0
        if kind == "discovery":
            for flag, key, label in ((enabled.recommendations,"recommendations","recommendation"),
                                     (enabled.manual_review,"review_jobs","manual_review")):
                for job in result.get(key, []) if flag else []:
                    count += self.notify(db,run_id,f'{label}:{job["job_id"]}:{job["description_hash"]}',label,
                                         job["title"],job["company"] or "",f'/jobs/{job["job_id"]}')
            error = result.get("search",{}).get("error_summary") or ""
            if any(term in error.casefold() for term in ("authentication","authorization","oauth","credentials")):
                count += self.notify(db,run_id,"freehire-auth:"+now.date().isoformat(),"authorization",
                                     "Freehire authorization required","Open Settings to review the local connection.")
        if kind in {"deadlines","followups"} and enabled.reminders:
            for task in result["tasks"]:
                bucket = reminder_bucket(task, now, enabled)
                if bucket:
                    count += self.notify(db,run_id,f'{task["application_id"]}:{task["record_id"]}:{task["name"]}:{task["due"]}:{bucket}',
                                         task["kind"],task["name"],f'{task["company"]}: {task["due"]}',f'/tracker/{task["application_id"]}')
        return count

    async def run(self, kind, trigger="manual", schedule_id=None, bounded=False, now=None, *, provider: Provider = "freehire"):
        if kind == "discovery" or provider != "freehire":
            require_capability(provider, "scheduled_execution" if trigger == "scheduled" or schedule_id is not None
                               else "persistent_ingestion")
        now = now or datetime.now(timezone.utc)
        started = perf_counter()
        with ingestion_lock(self.path.with_suffix(".automation.db")):
            with self.engine.begin() as db:
                db.exec_driver_sql("BEGIN IMMEDIATE")
                db.execute(update(runs).where(runs.c.status=="running").values(status="interrupted",ended_at=now_utc()))
                if schedule_id:
                    current = db.execute(select(schedules).where(schedules.c.id==schedule_id)).mappings().one_or_none()
                    if not current or not current["enabled"] or not current["next_at"] or current["next_at"] > utc(now):
                        return None
                    definition = Definition.model_validate(current["definition"])
                    db.execute(update(schedules).where(schedules.c.id==schedule_id).values(next_at=utc(next_slot(definition,now))))
                    if not definition.catch_up and now-datetime.fromisoformat(current["next_at"]) > timedelta(minutes=2):
                        return None
                    db.execute(update(schedules).where(schedules.c.id==schedule_id).values(last_at=utc(now)))
                    kind = definition.kind
                run_id = db.scalar(insert(runs).values(kind=kind,trigger=trigger,schedule_id=schedule_id,
                    started_at=utc(now),status="running",result={}).returning(runs.c.id))
            result = {}
            status = "completed"
            try:
                result = await self.discover(run_id,bounded) if kind=="discovery" else self.tracker_result(kind,now)
                outcome = result.get("search",{}).get("status","completed")
                status = outcome if outcome in {"failed","partial","degraded","interrupted"} else "completed"
                with self.engine.begin() as db:
                    result["notifications"] = self.publish(db,run_id,kind,result,now)
            except asyncio.CancelledError:
                status = "interrupted"
                raise
            except Exception as exc:
                status = "failed"
                result = (result or self.rows(runs,runs.c.id==run_id)[0]["result"]) | {"error":type(exc).__name__}
            finally:
                if status == "interrupted" and not result:
                    result = self.rows(runs,runs.c.id==run_id)[0]["result"]
                with self.engine.begin() as db:
                    db.execute(update(runs).where(runs.c.id==run_id).values(status=status,ended_at=now_utc(),
                        result=result | {"duration_seconds":round(perf_counter()-started,3)}))
            return self.rows(runs,runs.c.id==run_id)[0]

    async def tick(self, now=None):
        now = now or datetime.now(timezone.utc)
        try:
            with ingestion_lock(self.path.with_suffix(".automation.db")):
                with self.engine.begin() as db:
                    db.execute(update(runs).where(runs.c.status == "running").values(
                        status="interrupted", ended_at=now_utc()))
        except IngestionBusy:
            return
        for schedule in reversed(self.rows(schedules,schedules.c.enabled.is_(True),schedules.c.next_at<=utc(now))):
            try:
                await self.run(schedule["definition"]["kind"],"scheduled",schedule["id"],now=now)
            except IngestionBusy:
                return

