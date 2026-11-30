"""Local application tracker schema."""
from sqlalchemy import JSON, Boolean, Column, ForeignKey, Integer, MetaData, String, Table

from .schema_v1 import jobs

metadata = MetaData()
jobs.to_metadata(metadata)

applications = Table(
    "tracked_applications", metadata,
    Column("id", Integer, primary_key=True),
    Column("job_id", ForeignKey("jobs.id", ondelete="SET NULL"), index=True),
    Column("identity", String, nullable=False, index=True),
    Column("company", String, nullable=False, index=True),
    Column("title", String, nullable=False),
    Column("source", String, nullable=False, index=True),
    Column("status", String, nullable=False, index=True),
    Column("application_date", String, index=True),
    Column("archived", Boolean, nullable=False, default=False, index=True),
    Column("revision", Integer, nullable=False, default=1),
    Column("details", JSON, nullable=False),
    Column("job_snapshot", JSON),
    Column("resume_snapshot", JSON),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    sqlite_autoincrement=True,
)
events = Table(
    "application_timeline", metadata,
    Column("id", Integer, primary_key=True),
    Column("application_id", ForeignKey("tracked_applications.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("kind", String, nullable=False),
    Column("recorded_at", String, nullable=False),
    Column("occurred_on", String),
    Column("previous_status", String),
    Column("new_status", String),
    Column("notes", String),
    Column("references", JSON, nullable=False),
)
records = Table(
    "application_records", metadata,
    Column("id", Integer, primary_key=True),
    Column("application_id", ForeignKey("tracked_applications.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("kind", String, nullable=False),
    Column("payload", JSON, nullable=False),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    sqlite_autoincrement=True,
)
settings = Table(
    "application_tracker_settings", metadata,
    Column("id", Integer, primary_key=True),
    Column("timezone", String, nullable=False),
)
TABLES = [applications, events, records, settings]
