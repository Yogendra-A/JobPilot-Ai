"""Immutable database schema introduced by revision 0002."""
from sqlalchemy import JSON, Boolean, CheckConstraint, Column, ForeignKey, Integer, MetaData, String, Table, Text, UniqueConstraint

metadata = MetaData()

candidate_profiles = Table(
    "candidate_profiles", metadata,
    Column("id", Integer, primary_key=True),
    Column("profile", JSON, nullable=False),
    Column("preferences", JSON, nullable=False),
    Column("field_provenance", JSON, nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    CheckConstraint("id = 1", name="ck_candidate_singleton"),
)

resume_blobs = Table(
    "resume_blobs", metadata,
    Column("sha256", String(64), primary_key=True),
    Column("storage_key", String, nullable=False, unique=True),
    Column("size_bytes", Integer, nullable=False),
    CheckConstraint("size_bytes > 0", name="ck_resume_nonempty"),
)

resumes = Table(
    "resumes", metadata,
    Column("id", Integer, primary_key=True),
    Column("candidate_id", ForeignKey("candidate_profiles.id"), nullable=False, index=True),
    Column("sha256", ForeignKey("resume_blobs.sha256"), nullable=False, index=True),
    Column("original_filename", String, nullable=False),
    Column("name", String, nullable=False),
    Column("resume_type", String, nullable=False, index=True),
    Column("target_roles", JSON, nullable=False),
    Column("active", Boolean, nullable=False),
    Column("version_label", String),
    Column("uploaded_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Column("parsed_at", String),
    Column("parse_status", String, nullable=False),
    Column("parse_warnings", JSON, nullable=False),
    Column("page_count", Integer, nullable=False),
    Column("artifact_key", String, unique=True),
    sqlite_autoincrement=True,
)

resume_evidence = Table(
    "resume_evidence", metadata,
    Column("id", Integer, primary_key=True),
    Column("resume_id", ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("field", String, nullable=False, index=True),
    Column("entity_key", String, nullable=False),
    Column("value", JSON, nullable=False),
    Column("section", String, nullable=False),
    Column("page", Integer, nullable=False),
    Column("snippet", Text, nullable=False),
    Column("method", String, nullable=False),
    Column("verification", String, nullable=False),
    Column("fingerprint", String(64), nullable=False),
    UniqueConstraint("resume_id", "fingerprint", name="uq_resume_evidence_fingerprint"),
    sqlite_autoincrement=True,
)
