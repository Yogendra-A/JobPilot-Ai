from sqlalchemy import JSON, Column, ForeignKey, Integer, MetaData, String, Table
from .schema_v1 import companies, jobs

metadata = MetaData()
companies.to_metadata(metadata)
jobs.to_metadata(metadata)
research = Table(
    "recruitment_research", metadata,
    Column("id", Integer, primary_key=True),
    Column("company_id", ForeignKey("companies.id"), nullable=False, index=True),
    Column("job_id", ForeignKey("jobs.id"), index=True),
    Column("kind", String, nullable=False, index=True),
    Column("payload", JSON, nullable=False),
    Column("created_at", String, nullable=False),
    sqlite_autoincrement=True,
)
