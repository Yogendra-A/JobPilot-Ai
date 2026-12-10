"""Immutable assessment persistence with input-based invalidation."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ..candidate_store import CandidateError, CandidateStore
from ..discovery_policy import require_job_persistence
from ..job_normalization import folded, location_parts, now_utc
from ..schema_v1 import companies, jobs
from ..schema_v3 import match_assessments, match_run_jobs, match_runs
from .domain import ALGORITHM, Requirement, Rules, SkillLexicon, digest, load_rules
from .eligibility import vacancy_quality
from .engine import assess
from .evidence import load_evidence
from .requirements import extract_requirements


@dataclass(frozen=True)
class Snapshot:
    fingerprint: str
    description_hash: str
    requirements: list[Requirement]


class MatchStore:
    def __init__(self, candidate_store: CandidateStore, rules: Rules | None = None, now: datetime | None = None):
        self.store = candidate_store
        self.engine = candidate_store.engine
        self.rules = rules or load_rules()
        self.now = now
        self.lexicon = SkillLexicon(self.rules)
        self.candidate = load_evidence(candidate_store, self.lexicon)
        self.resume_versions = self.candidate.resume_versions
        self.rule_digest = digest([self.rules.model_dump(), self.lexicon.aliases])

    def _clock(self) -> datetime:
        return self.now or datetime.now(timezone.utc)

    @staticmethod
    def _jobs():
        return select(jobs, companies.c.name.label("company")).select_from(
            jobs.outerjoin(companies, jobs.c.company_id == companies.c.id),
        )

    def job(self, job_id: int) -> dict:
        with self.engine.connect() as connection:
            row = connection.execute(self._jobs().where(jobs.c.id == job_id)).mappings().one_or_none()
        if row is None:
            raise CandidateError("job_not_found", 404)
        return dict(row)

    def snapshot(self, job: dict, now: datetime) -> Snapshot:
        description_hash = hashlib.sha256((job.get("description") or "").encode()).hexdigest()
        fields = (
            "title", "description", "mandatory_requirements", "preferred_requirements", "skills", "category", "company",
            "work_mode", "countries", "cities", "original_location", "employment_type", "salary_min", "salary_max",
            "salary_currency", "salary_period", "vacancy_status", "closed_at", "reality", "fake_freshness",
            "ghost_level", "review_flags", "application_url", "freehire_url",
        )
        lexicon = SkillLexicon(self.rules, job.get("skills"))
        requirements = extract_requirements(job, lexicon)
        quality = vacancy_quality(job, requirements, self.rules, now)
        fingerprint = digest([
            {field: job.get(field) for field in fields}, self.candidate.version,
            self.resume_versions, ALGORITHM, self.rule_digest, quality["verification_stale"], quality["deadline_passed"],
        ])
        return Snapshot(fingerprint, description_hash, requirements)

    @staticmethod
    def _public(row, job: dict, *, stale: bool, detail: bool = True) -> dict:
        summary = {key: row[key] for key in ("id", "job_id", "eligibility", "disposition", "overall_score",
                                               "preference_suitability", "evaluated_at", "recommended_resume_id")}
        summary.update(stale=stale, title=job.get("title"), company=job.get("company"), role_category=job.get("role_category"),
                       location=job.get("original_location"), vacancy_status=job.get("vacancy_status") or "unknown",
                       reality=job.get("reality"), fake_freshness=job.get("fake_freshness"))
        if detail:
            summary["assessment"] = row["result"]
            summary["versions"] = {key: row[key] for key in (
                "job_description_hash", "candidate_version", "resume_versions", "rule_version", "rule_digest", "algorithm_version",
            )}
        return summary

    def _lookup(self, job: dict, snapshot: Snapshot):
        with self.engine.connect() as connection:
            return connection.execute(select(match_assessments).where(
                match_assessments.c.job_id == job["id"], match_assessments.c.input_fingerprint == snapshot.fingerprint,
            )).mappings().one_or_none()

    def evaluate(self, job: dict, now: datetime) -> tuple[dict, bool]:
        require_job_persistence(job)
        snapshot = self.snapshot(job, now)
        existing = self._lookup(job, snapshot)
        if existing is not None:
            return self._public(existing, job, stale=False), True
        result = assess(job, self.candidate, self.rules, SkillLexicon(self.rules, job.get("skills")), now, snapshot.requirements)
        selected = result["recommended_resume"]
        with self.engine.begin() as connection:
            statement = sqlite_insert(match_assessments).values(
                job_id=job["id"], input_fingerprint=snapshot.fingerprint, job_description_hash=snapshot.description_hash,
                candidate_version=self.candidate.version, resume_versions=self.resume_versions, algorithm_version=ALGORITHM,
                rule_version=self.rules.version, rule_digest=self.rule_digest, evaluated_at=now_utc(),
                eligibility=result["eligibility"], disposition=result["disposition"], overall_score=result["score"]["score"],
                preference_suitability=result["preference_suitability"]["status"],
                recommended_resume_id=selected["id"] if selected else None, result=result,
            ).on_conflict_do_nothing().returning(match_assessments)
            inserted = connection.execute(statement).mappings().one_or_none()
        return self._public(inserted or self._lookup(job, snapshot), job, stale=False), inserted is None

    def run(self, job_ids: list[int] | None = None, *, max_jobs: int | None = None) -> dict:
        started = perf_counter()
        now = self._clock()
        with self.engine.begin() as connection:
            query = self._jobs().order_by(jobs.c.id)
            if job_ids is not None:
                query = query.where(jobs.c.id.in_(job_ids))
            if max_jobs is not None:
                query = query.limit(max_jobs + 1)
            targets = [dict(row) for row in connection.execute(query).mappings()]
            if job_ids is not None and len(targets) != len(set(job_ids)):
                raise CandidateError("job_not_found", 404)
            if max_jobs is not None and len(targets) > max_jobs:
                raise CandidateError("match_batch_limit_exceeded", 422)
            for job in targets:
                require_job_persistence(job)
            run_id = connection.scalar(insert(match_runs).values(
                started_at=now_utc(), status="running", algorithm_version=ALGORITHM,
                rule_version=self.rules.version, candidate_version=self.candidate.version,
            ).returning(match_runs.c.id))
        created = reused = failed = 0
        validation_results = []
        try:
            for job in targets:
                summary, cached = self.evaluate(job, now)
                with self.engine.begin() as connection:
                    connection.execute(insert(match_run_jobs).values(
                        run_id=run_id, job_id=job["id"], assessment_id=summary["id"], result="reused" if cached else "evaluated",
                    ))
                reused += int(cached)
                created += int(not cached)
                validation_results.append(summary if job_ids and len(job_ids) == 1 else {
                    key: summary[key] for key in ("job_id", "eligibility", "disposition", "overall_score", "recommended_resume_id")
                })
        except Exception:
            failed = len(targets) - created - reused
            raise
        finally:
            duration = round(perf_counter() - started, 4)
            with self.engine.begin() as connection:
                connection.execute(update(match_runs).where(match_runs.c.id == run_id).values(
                    status="failed" if failed else "completed", completed_at=now_utc(), evaluated=created,
                    reused=reused, failed=failed, duration_seconds=duration,
                ))
        return {"run_id": run_id, "evaluated": created, "reused": reused, "failed": failed,
                "duration_seconds": duration, "items": validation_results}

    def current(self, job_id: int) -> dict:
        job = self.job(job_id)
        rows = self._latest([job], detail=True)
        if not rows:
            raise CandidateError("assessment_not_found", 404)
        return rows[0]

    def _latest(self, job_rows: list[dict], *, detail: bool = False) -> list[dict]:
        now = self._clock()
        with self.engine.connect() as connection:
            latest = select(match_assessments.c.job_id, func.max(match_assessments.c.id).label("latest_id")).group_by(
                match_assessments.c.job_id,
            ).subquery()
            previous = {row["job_id"]: row for row in connection.execute(select(match_assessments).join(
                latest, latest.c.latest_id == match_assessments.c.id,
            )).mappings()}
            output = []
            for job in job_rows:
                row = previous.get(job["id"])
                if not row:
                    continue
                snapshot = self.snapshot(job, now)
                stale = row["input_fingerprint"] != snapshot.fingerprint
                if stale:
                    cached = connection.execute(select(match_assessments).where(
                        match_assessments.c.job_id == job["id"], match_assessments.c.input_fingerprint == snapshot.fingerprint,
                    )).mappings().one_or_none()
                    if cached is not None:
                        row, stale = cached, False
                output.append(self._public(row, job, stale=stale, detail=detail))
        return output

    def list(self, *, limit: int = 30, offset: int = 0, **filters) -> dict:
        query = self._jobs()
        for key in ("company", "role", "location"):
            if value := filters.get(key):
                column = {"company": companies.c.normalized_name, "role": jobs.c.normalized_title, "location": jobs.c.normalized_location}[key]
                translated = location_parts(value)[2] if key == "location" else folded(value)
                query = query.where(column.contains(translated or "", autoescape=True))
        with self.engine.connect() as connection:
            targets = [dict(row) for row in connection.execute(query).mappings()]
        rows = [row for row in self._latest(targets, detail=False) if _matches(row, filters)]
        rows.sort(key=lambda row: (row["stale"], row["overall_score"] is None, -(row["overall_score"] or 0), row["job_id"]))
        return {"items": rows[offset:offset + limit], "total": len(rows), "limit": limit, "offset": offset}

    def stats(self) -> dict:
        with self.engine.connect() as connection:
            jobs_list = [dict(row) for row in connection.execute(self._jobs()).mappings()]
            history = connection.scalar(select(func.count()).select_from(match_assessments))
            runs = connection.scalar(select(func.count()).select_from(match_runs))
        rows = self._latest(jobs_list)
        return {"jobs": len(jobs_list), "assessed_jobs": len(rows), "stale": sum(row["stale"] for row in rows),
                "assessment_versions": history, "runs": runs,
                "eligibility": {state: sum(row["eligibility"] == state for row in rows if not row["stale"])
                                for state in ("ELIGIBLE", "INELIGIBLE", "NEEDS_REVIEW")},
                "disposition": {state: sum(row["disposition"] == state for row in rows if not row["stale"])
                                for state in ("PRIORITIZE", "SKIP", "REVIEW")}}

    def runs(self, limit: int, offset: int) -> dict:
        with self.engine.connect() as connection:
            rows = connection.execute(select(match_runs).order_by(match_runs.c.id.desc()).limit(limit).offset(offset)).mappings()
            total = connection.scalar(select(func.count()).select_from(match_runs))
            return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset}


def _matches(row: dict, filters: dict) -> bool:
    for key, value in filters.items():
        if value is None or key in {"company", "role", "location"}:
            continue
        score = row["overall_score"]
        if key == "score_min":
            if score is None or score < value:
                return False
        elif key == "score_max":
            if score is None or score > value:
                return False
        elif key == "manual_review":
            if (row["disposition"] == "REVIEW" or row["eligibility"] == "NEEDS_REVIEW") != value:
                return False
        elif row.get(key) != value:
            return False
    return True
