"""Loopback-only read models and controls for the local dashboard."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select

from .candidate_api import PrivateRoute, Store
from .candidate_store import CandidateError, stored_search_preferences
from .config import PROJECT_ROOT, get_settings
from .database import IngestionBusy, ingestion_lock
from .ingestion import configured_ingestion, verify_vacancies
from .job_normalization import timestamp, folded
from .jobs_api import JobFilters, Repository
from .matching.domain import Rules, load_rules
from .matching_api import Matches
from .mcp.freehire_search import SearchSession, make_client
from .schema_v1 import jobs, search_runs

router = APIRouter(prefix="/api/dashboard", route_class=PrivateRoute)
SETTINGS_LOCK = Lock()
SEARCH_FILE = PROJECT_ROOT / "config" / "search_preferences.json"
RULES_FILE = PROJECT_ROOT / "config" / "matching_rules.json"


class ExplorerFilters(JobFilters):
    sort: Literal["discovered", "posted", "score", "company", "title"] = "discovered"
    eligibility: Literal["ELIGIBLE", "INELIGIBLE", "NEEDS_REVIEW"] | None = None
    score_min: float | None = Field(None, ge=0, le=100)
    score_max: float | None = Field(None, ge=0, le=100)
    recommended_resume_id: int | None = Field(None, ge=1)
    run_id: int | None = Field(None, ge=1)

    @model_validator(mode="after")
    def valid_scores(self):
        if self.score_min is not None and self.score_max is not None and self.score_min > self.score_max:
            raise ValueError("Score minimum exceeds maximum.")
        return self


@router.get("/jobs")
def explore(repository: Repository, matches: Matches, filters: Annotated[ExplorerFilters, Query()]) -> dict:
    values = filters.model_dump(exclude={"eligibility", "score_min", "score_max", "recommended_resume_id"})
    match_filters = filters.model_dump(include={"eligibility", "score_min", "score_max", "recommended_resume_id"}, exclude_none=True)
    if match_filters or filters.sort == "score":
        match_query = matches._jobs()
        current = [row for row in matches._latest(_rows(repository, match_query)) if not row["stale"]]
        selected = [row for row in current if (
            (filters.eligibility is None or row["eligibility"] == filters.eligibility)
            and (filters.score_min is None or row["overall_score"] is not None and row["overall_score"] >= filters.score_min)
            and (filters.score_max is None or row["overall_score"] is not None and row["overall_score"] <= filters.score_max)
            and (filters.recommended_resume_id is None or row["recommended_resume_id"] == filters.recommended_resume_id)
        )]
        if match_filters:
            values["job_ids"] = [row["job_id"] for row in selected]
        if filters.sort == "score":
            values["scores"] = {row["job_id"]: row["overall_score"] for row in selected if row["overall_score"] is not None}
    page = repository.job_list(**values)
    _attach(matches, repository, page["items"])
    return page


def _rows(repository, statement):
    with repository.engine.connect() as connection:
        return [dict(row) for row in connection.execute(statement).mappings()]


def _attach(matches, repository, rows: list[dict]) -> None:
    if not rows:
        return
    full = _rows(repository, matches._jobs().where(jobs.c.id.in_([row["id"] for row in rows])))
    by_id = {row["job_id"]: row for row in matches._latest(full)}
    for row in rows:
        row["match"] = by_id.get(row["id"])


@router.get("/overview")
def overview(repository: Repository, matches: Matches) -> dict:
    recent = repository.job_list(limit=6, offset=0)["items"]
    _attach(matches, repository, recent)
    stats = matches.stats()
    current = matches.list(limit=100_000, stale=False)["items"]
    current.sort(key=lambda item: (item["evaluated_at"], item["id"]), reverse=True)
    preference_skips = sum(item["preference_suitability"] == "MISMATCH" and item["disposition"] == "SKIP"
                           and item["eligibility"] != "INELIGIBLE" for item in current)
    since = timestamp(datetime.now(timezone.utc) - timedelta(hours=24))
    with repository.engine.connect() as connection:
        new_jobs = connection.scalar(select(func.count()).select_from(jobs).where(jobs.c.discovered_at >= since))
        last = connection.execute(select(search_runs).where(search_runs.c.status == "completed").order_by(
            search_runs.c.completed_at.desc(), search_runs.c.id.desc(),
        ).limit(1)).mappings().first()
    candidate = matches.candidate
    fields = {
        "Graduation status": any(row.get("graduation_status") for row in candidate.profile.get("education", [])),
        "Academic percentage": any(row.get("percentage") is not None for row in candidate.profile.get("education", [])),
        "Work authorization": bool(candidate.profile.get("personal", {}).get("work_authorized_countries")),
        "Education": candidate.confirmed("education"),
        "Experience": candidate.confirmed("experience"),
        "Preferred locations": bool(candidate.preferences.get("preferred_locations")),
        "Joining availability": bool(candidate.preferences.get("available_from") or candidate.preferences.get("joining_availability")),
        "Candidate name": bool(candidate.profile.get("personal", {}).get("name")),
    }
    return {"catalog": repository.stats(), "matching": stats,
            "recommended": sum(row["disposition"] == "PRIORITIZE" and row["eligibility"] == "ELIGIBLE"
                               and row["vacancy_status"] == "open" and row["preference_suitability"] == "ALIGNED" for row in current),
            "preference_skips": preference_skips, "new_jobs": new_jobs, "active_resumes": len(candidate.resumes),
            "profile": {"completed": sum(fields.values()), "total": len(fields), "missing": [name for name, filled in fields.items() if not filled]},
            "recent_jobs": recent, "recent_matches": current[:5], "recent_runs": repository.run_list(4, 0)["items"],
            "last_success": dict(last) if last else None}


class VerifyRequest(BaseModel):
    job_id: int | None = Field(None, ge=1)
    limit: int = Field(20, ge=1, le=50)


@router.post("/verify-vacancies")
async def verify(repository: Repository, payload: VerifyRequest) -> dict:
    if payload.job_id is not None:
        job = await asyncio.to_thread(repository.job, payload.job_id)
        if not job:
            raise CandidateError("job_not_found", 404)
        slugs = [job["freehire_slug"]]
    else:
        slugs = await asyncio.to_thread(repository.vacancy_targets, payload.limit)
    try:
        with ingestion_lock(Path(repository.engine.url.database)):
            return await verify_vacancies(repository, SearchSession(make_client(get_settings())), slugs)
    except IngestionBusy:
        raise CandidateError("ingestion_or_verification_already_running", 409) from None


@router.get("/settings")
def settings(repository: Repository) -> dict:
    rules = load_rules()
    return {"search": configured_ingestion(stored_search_preferences(repository.engine)).model_dump(),
            "weights": rules.weights, "paid_internships_only": rules.paid_internships_only,
            "rest_fallback": get_settings().freehire_allow_rest_fallback}


class SettingsPatch(BaseModel):
    posted_within_days: Literal[3, 7, 14, 30] | None = None
    page_size: int | None = Field(None, ge=1, le=100)
    max_pages: int | None = Field(None, ge=1, le=20)
    detail_concurrency: int | None = Field(None, ge=1, le=4)
    weights: dict[str, float] | None = None


def _replace_json(path: Path, data: dict) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".dashboard-", suffix=".tmp", delete=False,
                                mode="w", encoding="utf-8") as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@router.patch("/settings")
def update_settings(repository: Repository, patch: SettingsPatch) -> dict:
    values = patch.model_dump(exclude_none=True)
    weights = values.pop("weights", None)
    if values and weights is not None:
        raise CandidateError("save_search_defaults_and_weights_separately")
    with SETTINGS_LOCK:
        if values:
            data = json.loads(SEARCH_FILE.read_text(encoding="utf-8-sig"))
            _replace_json(SEARCH_FILE, {**data, **values})
        if weights is not None:
            rules = Rules.model_validate({**load_rules().model_dump(), "weights": weights})
            _replace_json(RULES_FILE, rules.model_dump())
    return settings(repository)


@router.get("/profile-evidence")
def profile_evidence(store: Store) -> dict:
    return {"items": store.review()}


def _decision_tags(result: dict) -> set[str]:
    tags = set()
    if result["eligibility"] == "INELIGIBLE":
        tags.add("eligibility")
    if result["preference_suitability"]["status"] == "MISMATCH":
        tags.add("preferences")
    if any("explicitly states the internship is unpaid" in reason for reason in result["preference_suitability"]["mismatches"]):
        tags.add("unpaid")
    if result["vacancy"]["status"] in {"closed", "not_found"} or result["vacancy"]["deadline_passed"]:
        tags.add("closed")
    if result["disposition"] == "SKIP" and not tags:
        tags.add("other")
    kinds = {item["kind"] for item in result["requirements"]
             if item["outcome"] == "UNKNOWN" and item["priority"] == "mandatory"}
    if kinds & {"degree", "student_status", "graduation_year", "cgpa_min", "percentage_min", "discipline", "student_or_graduate"}:
        tags.add("education")
    if kinds & {"skills", "project_evidence", "certification"}:
        tags.add("skills")
    if kinds & {"experience", "fresher"}:
        tags.add("experience")
    if kinds & {"remote_country", "work_authorization", "joining", "location_requirement", "relocation"}:
        tags.add("availability")
    if result["vacancy"]["warnings"]:
        tags.add("freshness")
    if not tags:
        tags.add("other")
    return tags


@router.get("/decisions")
def decisions(repository: Repository, matches: Matches, mode: Literal["recommendations", "review", "skipped"],
              limit: Annotated[int, Query(ge=1, le=50)] = 12, offset: Annotated[int, Query(ge=0)] = 0,
              company: Annotated[str, Query(max_length=100)] = "", reason: str = "",
              sort: Literal["score", "recent", "company"] = "score") -> dict:
    source = _rows(repository, matches._jobs())
    by_id = {row["id"]: row for row in source}
    selected = []
    state = {"recommendations": "PRIORITIZE", "review": "REVIEW", "skipped": "SKIP"}[mode]
    for row in matches._latest(source, detail=True):
        if row["stale"] or row["disposition"] != state:
            continue
        if mode == "recommendations" and (row["eligibility"], row["vacancy_status"], row["preference_suitability"]) != ("ELIGIBLE", "open", "ALIGNED"):
            continue
        if company and (folded(company) or "") not in (folded(row["company"]) or ""):
            continue
        result = row["assessment"]
        tags = _decision_tags(result)
        if reason and reason not in tags:
            continue
        job = by_id[row["job_id"]]
        selected.append({key: value for key, value in row.items() if key not in {"assessment", "versions"}} | {
            "employment_type": job["employment_type"], "posted_at": job["posted_at"],
            "application_url": result["application_url"], "reasons": sorted(tags), "assessment": {
                key: result[key] for key in ("hard_failures", "uncertain_requirements", "preference_suitability",
                                             "vacancy", "recommended_resume")
            } | {"matched_skills": result["skill_evidence"]["matched"],
                 "requirements": [item for item in result["requirements"] if item["priority"] == "mandatory"
                                  and item["outcome"] in ({"PASS"} if mode == "recommendations" else {"FAIL", "UNKNOWN"})]},
        })
    if sort == "score":
        selected.sort(key=lambda row: (row["overall_score"] is None, -(row["overall_score"] or 0), row["job_id"]))
    elif sort == "company":
        selected.sort(key=lambda row: (folded(row["company"]) or "", row["job_id"]))
    else:
        selected.sort(key=lambda row: (row["posted_at"] or "", row["job_id"]), reverse=True)
    return {"items": selected[offset:offset + limit], "total": len(selected), "limit": limit, "offset": offset}

