"""Local-only API for private assessment results."""
from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator

from .candidate_api import PrivateRoute, Store
from .matching.store import MatchStore

router = APIRouter(prefix="/api", route_class=PrivateRoute)


def get_match_store(store: Store) -> MatchStore:
    return MatchStore(store)


Matches = Annotated[MatchStore, Depends(get_match_store)]


class EvaluationRequest(BaseModel):
    job_id: int = Field(ge=1)


class Filters(BaseModel):
    limit: int = Field(30, ge=1, le=100)
    offset: int = Field(0, ge=0)
    eligibility: Literal["ELIGIBLE", "INELIGIBLE", "NEEDS_REVIEW"] | None = None
    score_min: float | None = Field(None, ge=0, le=100)
    score_max: float | None = Field(None, ge=0, le=100)
    company: str | None = Field(None, min_length=1, max_length=100)
    role: str | None = Field(None, min_length=1, max_length=100)
    location: str | None = Field(None, min_length=1, max_length=100)
    recommended_resume_id: int | None = Field(None, ge=1)
    vacancy_status: Literal["open", "closed", "not_found", "unknown"] | None = None
    reality: str | None = Field(None, max_length=40)
    fake_freshness: bool | None = None
    manual_review: bool | None = None
    stale: bool | None = None

    @model_validator(mode="after")
    def check_score_range(self):
        if self.score_min is not None and self.score_max is not None and self.score_max < self.score_min:
            raise ValueError("Score range is inverted.")
        return self


@router.post("/matches/evaluate")
def evaluate(store: Matches, payload: EvaluationRequest) -> dict:
    return store.run([payload.job_id])


@router.post("/matches/evaluate-all")
def evaluate_all(store: Matches) -> dict:
    return store.run(max_jobs=200)


@router.get("/matches")
def list_matches(store: Matches, filters: Annotated[Filters, Query()]) -> dict:
    return store.list(**filters.model_dump())


@router.get("/matches/stats")
def match_stats(store: Matches) -> dict:
    return store.stats()


@router.get("/matches/{job_id}")
@router.get("/jobs/{job_id}/match")
def match_detail(store: Matches, job_id: int) -> dict:
    return store.current(job_id)


@router.get("/jobs/{job_id}/requirements")
def job_requirements(store: Matches, job_id: int) -> dict:
    return {"job_id": job_id, "requirements": [
        asdict(item) for item in store.snapshot(store.job(job_id), store._clock()).requirements
    ]}


@router.get("/recommendations")
def recommendations(store: Matches, review: bool = False, limit: Annotated[int, Query(ge=1, le=100)] = 30,
                    offset: Annotated[int, Query(ge=0)] = 0) -> dict:
    if review:
        return store.list(limit=limit, offset=offset, stale=False, disposition="REVIEW")
    return store.list(limit=limit, offset=offset, stale=False, disposition="PRIORITIZE",
                      eligibility="ELIGIBLE", vacancy_status="open", preference_suitability="ALIGNED")


@router.get("/match-runs")
def match_runs(store: Matches, limit: Annotated[int, Query(ge=1, le=100)] = 30,
               offset: Annotated[int, Query(ge=0)] = 0) -> dict:
    return store.runs(limit, offset)
