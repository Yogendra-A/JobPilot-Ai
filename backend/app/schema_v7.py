from sqlalchemy import JSON, Boolean, Column, ForeignKey, Integer, MetaData, String, Table

metadata = MetaData()
schedules = Table("automation_schedules", metadata,
    Column("id", Integer, primary_key=True), Column("name", String, nullable=False),
    Column("enabled", Boolean, nullable=False), Column("definition", JSON, nullable=False),
    Column("next_at", String, index=True), Column("last_at", String),
    Column("created_at", String, nullable=False), Column("updated_at", String, nullable=False))
runs = Table("automation_runs", metadata,
    Column("id", Integer, primary_key=True), Column("schedule_id", ForeignKey("automation_schedules.id"), index=True),
    Column("kind", String, nullable=False), Column("trigger", String, nullable=False),
    Column("started_at", String, nullable=False), Column("ended_at", String),
    Column("status", String, nullable=False, index=True), Column("result", JSON, nullable=False))
notifications = Table("local_notifications", metadata,
    Column("id", Integer, primary_key=True), Column("run_id", ForeignKey("automation_runs.id")),
    Column("key", String, nullable=False, unique=True), Column("kind", String, nullable=False),
    Column("title", String, nullable=False), Column("message", String, nullable=False),
    Column("target", String), Column("created_at", String, nullable=False),
    Column("read_at", String, index=True), Column("dismissed", Boolean, nullable=False, default=False))
preferences = Table("automation_preferences", metadata,
    Column("id", Integer, primary_key=True), Column("settings", JSON, nullable=False))

