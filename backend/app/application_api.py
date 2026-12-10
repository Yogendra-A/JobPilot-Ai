"""Private application materials and local exports."""
import json
from dataclasses import asdict
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, insert, select

from .application_writer import DraftRequest, TemplateWriter, Writer, collect, fits
from .candidate_api import PrivateRoute
from .candidate_store import CandidateError
from .discovery_policy import require_job_persistence
from .config import PROJECT_ROOT
from .job_normalization import now_utc
from .matching.domain import SkillLexicon, digest
from .matching.eligibility import vacancy_quality
from .matching_api import Matches
from .matching.store import MatchStore
from .schema_v4 import drafts, versions

router = APIRouter(prefix="/api", route_class=PrivateRoute)
EXPORT_ROOT = PROJECT_ROOT / "data" / "applications" / "exports"


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(gt=0)
    text: str = Field(max_length=20000)
    status: Literal["draft", "ready"] = "draft"


class Regenerate(BaseModel):
    version: int = Field(gt=0)


class Export(BaseModel):
    format: Literal["txt", "md", "json"]
    version: int = Field(gt=0)


class ApplicationDrafts:
    def __init__(self, match: MatchStore, writer: Writer | None = None):
        self.match = match
        self.engine = match.engine
        self.writer = writer or TemplateWriter()

    def source(self, job: dict, request: DraftRequest):
        resume = next((row for row in self.match.candidate.resumes if row["id"] == request.resume_id), None)
        snapshot = self.match.snapshot(job, self.match._clock())
        fingerprint = digest([snapshot.fingerprint, job.get("application_requirements"),
                              self.writer.name, request.model_dump()])
        return resume, snapshot, fingerprint

    def prepared(self, job: dict, request: DraftRequest) -> dict:
        resume, snapshot, fingerprint = self.source(job, request)
        if resume is None:
            raise CandidateError("active_resume_required", 422)
        lexicon = SkillLexicon(self.match.rules, job.get("skills"))
        terms = [item.snippet for item in snapshot.requirements if item.priority != "informational"]
        topics = {hit[0].casefold() for hit in lexicon.find(" ".join(terms))}
        facts = collect(self.match.candidate, resume, lexicon, topics)
        text, used, warnings = self.writer.write(request, job, facts)
        allowed = {fact for group in facts.values() for fact in group}
        if not fits(text, request) or any(fact not in allowed or fact.text not in text for fact in used):
            raise CandidateError("draft_validation_failed", 422)
        if not job.get("description"):
            warnings.append("The stored job has no full description.")
        if resume["parse_status"] not in {"parsed", "parsed_with_warnings"}:
            warnings.append("The selected resume has no usable parsed evidence.")
        if any(item["verification"] != "confirmed" for item in resume["skills"]) or resume["projects"]:
            warnings.append("Extracted resume material is for review. Only confirmed profile qualifications enter generated text.")
        current = self.assessment(job["id"])
        if current is None or current["stale"]:
            warnings.append("A current eligibility assessment is unavailable.")
        elif current["eligibility"] == "INELIGIBLE":
            warnings.extend(["This job is ineligible.", *current["assessment"]["hard_failures"]])
        elif current["eligibility"] == "NEEDS_REVIEW":
            warnings.append("Eligibility requires manual review.")
        if job.get("vacancy_status") != "open":
            warnings.append("The vacancy is closed, unavailable or unverified. Check before proceeding.")
        return {
            "candidate_version": self.match.candidate.version, "resume_version": self.match.resume_versions[resume["id"]],
            "fingerprint": fingerprint, "settings": request.model_dump(), "generated_text": text, "text": text,
            "provider": self.writer.name, "evidence": [fact.reference() for fact in used],
            "warnings": list(dict.fromkeys(warnings)), "status": "draft", "updated_at": now_utc(),
        }

    def assessment(self, job_id: int) -> dict | None:
        try:
            return self.match.current(job_id)
        except CandidateError as exc:
            if exc.code != "assessment_not_found":
                raise
            return None

    def public(self, row: dict, job: dict) -> dict:
        resume, _, fingerprint = self.source(job, DraftRequest.model_validate(row["settings"]))
        output = {key: value for key, value in row.items() if key != "fingerprint"}
        return {**output, "stale": resume is None or fingerprint != row["fingerprint"]}

    @staticmethod
    def revision(connection, draft_id: int, version: int | None = None) -> dict:
        query = select(versions, drafts.c.job_id, drafts.c.created_at).join(drafts).where(drafts.c.id == draft_id)
        if version is not None:
            query = query.where(versions.c.version == version)
        row = connection.execute(query.order_by(versions.c.version.desc()).limit(1)).mappings().one_or_none()
        if row is None:
            raise CandidateError("draft_not_found", 404)
        return dict(row)

    def create(self, request: DraftRequest) -> dict:
        job = self.match.job(request.job_id)
        require_job_persistence(job)
        values = self.prepared(job, request)
        with self.engine.begin() as connection:
            draft_id = connection.scalar(insert(drafts).values(job_id=request.job_id, created_at=now_utc()).returning(drafts.c.id))
            connection.execute(insert(versions).values(draft_id=draft_id, version=1, **values))
            row = self.revision(connection, draft_id)
        return self.public(row, job)

    def revise(self, draft_id: int, change: Edit | Regenerate) -> dict:
        with self.engine.connect() as connection:
            previous = self.revision(connection, draft_id)
        job = self.match.job(previous["job_id"])
        require_job_persistence(job)
        request = DraftRequest.model_validate(previous["settings"])
        if isinstance(change, Edit):
            if not fits(change.text, request):
                raise CandidateError("draft_length_limit_exceeded", 422)
            if change.status == "ready" and self.public(previous, job)["stale"]:
                raise CandidateError("stale_draft_regeneration_required", 409)
            if change.status == "ready" and not change.text.strip():
                raise CandidateError("ready_draft_requires_text", 422)
            values = {key: previous[key] for key in versions.c.keys() if key not in {"draft_id", "version"}}
            values.update(text=change.text, status=change.status, updated_at=now_utc())
        else:
            values = self.prepared(job, request)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            if self.revision(connection, draft_id)["version"] != change.version:
                raise CandidateError("draft_version_conflict", 409)
            connection.execute(insert(versions).values(draft_id=draft_id, version=change.version + 1, **values))
            row = self.revision(connection, draft_id)
        return self.public(row, job)

    def list(self, job_id: int, limit: int, offset: int) -> dict:
        job = self.match.job(job_id)
        with self.engine.connect() as connection:
            query = select(drafts.c.id).where(drafts.c.job_id == job_id)
            ids = connection.scalars(query.order_by(drafts.c.id.desc()).limit(limit).offset(offset)).all()
            total = connection.scalar(select(func.count()).select_from(query.subquery()))
            rows = [self.revision(connection, item) for item in ids]
        return {"items": [self.public(row, job) for row in rows], "total": total}

    def history(self, draft_id: int, limit: int, offset: int) -> dict:
        with self.engine.connect() as connection:
            row = self.revision(connection, draft_id)
            query = select(versions.c.version).where(versions.c.draft_id == draft_id)
            sequence = connection.scalars(query.order_by(versions.c.version.desc()).limit(limit).offset(offset)).all()
            total = connection.scalar(select(func.count()).select_from(query.subquery()))
            rows = [self.revision(connection, draft_id, version) for version in sequence]
        job = self.match.job(row["job_id"])
        return {"items": [self.public(item, job) for item in rows], "total": total}

    def readiness(self, job_id: int) -> dict:
        job = self.match.job(job_id)
        assessment = self.assessment(job_id)
        current = assessment if assessment and not assessment["stale"] else None
        evidence = self.match.candidate
        snapshot = self.match.snapshot(job, self.match._clock())
        fields = [
            ("education", "Education"), ("experience", "Experience"), ("personal.work_authorized_countries", "Work authorization"),
        ]
        missing = [label for field, label in fields if not evidence.confirmed(field)]
        for key, label in (("joining_availability", "Joining availability"), ("minimum_compensation", "Compensation preferences")):
            if not evidence.preferences.get(key):
                missing.append(label)
        requirements = job.get("application_requirements") or []
        with self.engine.connect() as connection:
            ids = connection.scalars(select(drafts.c.id).where(drafts.c.job_id == job_id)).all()
            items = [self.revision(connection, item) for item in ids]
        return {"job_id": job_id, "title": job["title"], "company": job.get("company"),
                "vacancy": vacancy_quality(job, snapshot.requirements, self.match.rules, self.match._clock()),
                "eligibility": current["eligibility"] if current else None,
                "assessment_stale": bool(assessment and assessment["stale"]),
                "preference_suitability": current["preference_suitability"] if current else None,
                "score": current["overall_score"] if current else None,
                "hard_failures": current["assessment"]["hard_failures"] if current else [],
                "recommended_resume_id": current["recommended_resume_id"] if current else None,
                "application_url": job.get("application_url"),
                "application_requirements": requirements,
                "known_questions": [item for item in requirements if "?" in item],
                "missing_profile": missing,
                "draft_count": len(items),
                "ready_count": sum(item["status"] == "ready" and not self.public(item, job)["stale"] for item in items)}

    def suggest(self, job_id: int, resume_id: int) -> dict:
        job = self.match.job(job_id)
        resume = next((item for item in self.match.candidate.resumes if item["id"] == resume_id), None)
        if resume is None:
            raise CandidateError("active_resume_required", 422)
        requirements = self.match.snapshot(job, self.match._clock()).requirements
        lexicon = SkillLexicon(self.match.rules, job.get("skills"))
        terms = {lexicon.canonical(hit[0]) for item in requirements if item.priority != "informational"
                 for hit in lexicon.find(item.snippet)}
        resume_terms = self.match.candidate.skill_index(lexicon, resume)
        documented = sorted(term for term in terms if term.casefold() in resume_terms)
        missing = sorted(terms - set(documented))
        confirmed = {lexicon.canonical(item["original_name"]).casefold()
                     for item in self.match.candidate.profile.get("skills", []) if item["verification"] == "confirmed"}
        keywords = [term for term in missing if term.casefold() in confirmed]
        projects = [item for item in resume["projects"] if set(item["skills"]) & terms]
        return {"documented_skills": documented, "missing_evidence": missing, "supported_keywords": keywords,
                "projects": projects, "requirements": [asdict(item) for item in requirements],
                "suggestions": (["Move relevant documented projects or skills earlier when the evidence supports the change."]
                                if documented or projects else []) +
                               (["Use the job’s wording for the confirmed keywords below where it accurately describes your work."]
                                if keywords else []) +
                               (["Describe the action you took and the technology you used. Include results only when you can verify them."]
                                if projects else [])}


def get_application_store(match: Matches) -> ApplicationDrafts:
    return ApplicationDrafts(match)


Applications = Annotated[ApplicationDrafts, Depends(get_application_store)]


@router.post("/application-drafts/generate", status_code=201)
def generate(store: Applications, request: DraftRequest):
    return store.create(request)


@router.get("/application-drafts")
def list_drafts(store: Applications, job_id: Annotated[int, Query(gt=0)],
                limit: Annotated[int, Query(ge=1, le=50)] = 20, offset: Annotated[int, Query(ge=0)] = 0):
    return store.list(job_id, limit, offset)


@router.get("/application-drafts/{draft_id}")
def draft_detail(store: Applications, draft_id: int, version: Annotated[int | None, Query(gt=0)] = None):
    with store.engine.connect() as connection:
        row = store.revision(connection, draft_id, version)
    return store.public(row, store.match.job(row["job_id"]))


@router.patch("/application-drafts/{draft_id}")
def edit(store: Applications, draft_id: int, request: Edit):
    return store.revise(draft_id, request)


@router.post("/application-drafts/{draft_id}/regenerate")
def regenerate(store: Applications, draft_id: int, request: Regenerate):
    return store.revise(draft_id, request)


@router.get("/application-drafts/{draft_id}/versions")
def history(store: Applications, draft_id: int, limit: Annotated[int, Query(ge=1, le=50)] = 20,
            offset: Annotated[int, Query(ge=0)] = 0):
    return store.history(draft_id, limit, offset)


@router.delete("/application-drafts/{draft_id}", status_code=204)
def remove(store: Applications, draft_id: int):
    with store.engine.begin() as connection:
        if not connection.execute(delete(drafts).where(drafts.c.id == draft_id)).rowcount:
            raise CandidateError("draft_not_found", 404)


def save_export(content: str, filename: str) -> None:
    expected = PROJECT_ROOT.resolve() / "data" / "applications" / "exports"
    if EXPORT_ROOT.resolve() != expected:
        raise CandidateError("invalid_export_directory", 409)
    try:
        EXPORT_ROOT.mkdir(parents=True, exist_ok=True)
        with (EXPORT_ROOT / filename).open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    except OSError:
        raise CandidateError("export_write_failed", 409) from None


@router.post("/application-drafts/{draft_id}/export", status_code=201)
def export(store: Applications, draft_id: int, request: Export):
    with store.engine.connect() as connection:
        row = store.revision(connection, draft_id, request.version)
        content = row["text"]
        if request.format == "json":
            custom = versions.alias("custom")
            latest = select(func.max(custom.c.version)).where(custom.c.draft_id == drafts.c.id).correlate(drafts)
            rows = connection.execute(select(versions.c.settings, versions.c.text).join(drafts).where(
                drafts.c.job_id == row["job_id"], versions.c.version == latest.scalar_subquery(),
                versions.c.settings["material"].as_string() == "custom",
            ).order_by(drafts.c.id)).mappings()
            content = json.dumps([{"question": item["settings"]["question"], "answer": item["text"]} for item in rows],
                                 ensure_ascii=False, indent=2)
    material = row["settings"]["material"]
    if request.format == "md":
        # Indent untrusted user and job text as a literal Markdown block.
        content = "# " + material.replace("_", " ").title() + "\n\n" + "\n".join("    " + line for line in content.splitlines())
    filename = f"job-{row['job_id']}-draft-{draft_id}-v{row['version']}-{uuid4().hex[:12]}.{request.format}"
    require_job_persistence(store.match.job(row["job_id"]))
    save_export(content, filename)
    return {"filename": filename}


@router.get("/jobs/{job_id}/application-readiness")
def readiness(store: Applications, job_id: int):
    return store.readiness(job_id)


@router.get("/jobs/{job_id}/resume-suggestions")
def suggestions(store: Applications, job_id: int, resume_id: Annotated[int, Query(gt=0)]):
    return store.suggest(job_id, resume_id)
