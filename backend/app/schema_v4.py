"""Local application draft families and immutable revisions."""
from sqlalchemy import JSON, Column, ForeignKey, Integer, MetaData, String, Table, Text

from .schema_v1 import jobs

metadata = MetaData()
jobs.to_metadata(metadata)
drafts = Table(
    "application_drafts", metadata,
    Column("id", Integer, primary_key=True),
    Column("job_id", ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("created_at", String, nullable=False),
    sqlite_autoincrement=True,
)
versions = Table(
    "application_draft_versions", metadata,
    Column("draft_id", ForeignKey("application_drafts.id", ondelete="CASCADE"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("candidate_version", String, nullable=False),
    Column("resume_version", String, nullable=False),
    Column("fingerprint", String, nullable=False),
    Column("settings", JSON, nullable=False),
    Column("generated_text", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("provider", String, nullable=False),
    Column("evidence", JSON, nullable=False),
    Column("warnings", JSON, nullable=False),
    Column("status", String, nullable=False),
    Column("updated_at", String, nullable=False),
)
