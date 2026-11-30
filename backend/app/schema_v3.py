"""Immutable schema for Phase 4 assessments."""
from sqlalchemy import JSON, Column, Float, ForeignKey, Integer, MetaData, String, Table, UniqueConstraint

from .schema_v1 import jobs

metadata = MetaData()

match_runs = Table(
    "match_runs", metadata,
    Column("id", Integer, primary_key=True),
    Column("started_at", String, nullable=False),
    Column("completed_at", String),
    Column("status", String, nullable=False),
    Column("algorithm_version", String, nullable=False),
    Column("rule_version", String, nullable=False),
    Column("candidate_version", String(64), nullable=False),
    Column("evaluated", Integer, nullable=False, default=0),
    Column("reused", Integer, nullable=False, default=0),
    Column("failed", Integer, nullable=False, default=0),
    Column("duration_seconds", Float),
)

match_assessments = Table(
    "match_assessments", metadata,
    Column("id", Integer, primary_key=True),
    Column("job_id", ForeignKey(jobs.c.id, ondelete="CASCADE"), nullable=False, index=True),
    Column("input_fingerprint", String(64), nullable=False),
    Column("job_description_hash", String(64), nullable=False),
    Column("candidate_version", String(64), nullable=False),
    Column("resume_versions", JSON, nullable=False),
    Column("algorithm_version", String, nullable=False),
    Column("rule_version", String, nullable=False),
    Column("rule_digest", String(64), nullable=False),
    Column("evaluated_at", String, nullable=False),
    Column("eligibility", String, nullable=False, index=True),
    Column("disposition", String, nullable=False, index=True),
    Column("preference_suitability", String, nullable=False),
    Column("overall_score", Float, index=True),
    Column("recommended_resume_id", Integer),
    Column("result", JSON, nullable=False),
    UniqueConstraint("job_id", "input_fingerprint", name="uq_match_assessment_input"),
)

match_run_jobs = Table(
    "match_run_jobs", metadata,
    Column("run_id", ForeignKey("match_runs.id", ondelete="CASCADE"), primary_key=True),
    Column("job_id", ForeignKey(jobs.c.id, ondelete="CASCADE"), primary_key=True),
    Column("assessment_id", ForeignKey("match_assessments.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("result", String, nullable=False),
)
