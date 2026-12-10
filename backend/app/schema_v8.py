from sqlalchemy import JSON, Boolean, Column, ForeignKey, Integer, MetaData, String, Table

metadata = MetaData()

source_imports = Table(
    "source_imports",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("filename", String, nullable=False),
    Column("file_hash", String, nullable=False, index=True),
    Column("format", String, nullable=False),
    Column("status", String, nullable=False),
    Column("row_count", Integer, nullable=False),
    Column("created_at", String, nullable=False),
    Column("summary", JSON, nullable=False),
)

company_watchlist = Table(
    "company_watchlist",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("import_id", ForeignKey("source_imports.id"), index=True),
    Column("company_name", String, nullable=False),
    Column("normalized_name", String, nullable=False, unique=True),
    Column("company_type", String),
    Column("locations", JSON, nullable=False),
    Column("notes", String),
    Column("careers_url", String),
    Column("direct_job_url", String),
    Column("ats_provider", String),
    Column("ats_board_token", String),
    Column("recruiter_info", JSON, nullable=False),
    Column("provenance", JSON, nullable=False),
    Column("active", Boolean, nullable=False, default=True),
    Column("last_checked_at", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
)

import_discovery_runs = Table(
    "import_discovery_runs",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("watchlist_ids", JSON, nullable=False),
    Column("status", String, nullable=False, index=True),
    Column("progress", JSON, nullable=False),
    Column("results", JSON, nullable=False),
    Column("error_summary", String),
    Column("started_at", String, nullable=False),
    Column("ended_at", String),
)
