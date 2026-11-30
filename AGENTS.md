# JobPilot AI agent guidance

## Architecture

The `backend/app` package contains the FastAPI application, environment configuration, and integrations. `FreehireClient` is the only external integration and uses the official Python MCP SDK over Freehire's hosted Streamable HTTP endpoint. JobPilot OAuth grants use Windows DPAPI and stay in ignored data/freehire-auth/. REST search fallback is opt-in and retains MCP error and provenance. `config/search_preferences.json` is user-editable input; the SQLite job catalog uses SQLAlchemy and Alembic. See docs/DATABASE.md for migration and integrity rules.

## Filesystem and privacy

Keep source, the virtual environment, databases, resumes, logs, caches, and generated artifacts under `E:\Projects\JobPilot-AI`. Use `.venv`, `cache/pip`, `cache/npm`, `cache/uv`, `cache/huggingface`, and `cache/temp` as configured by `scripts/setup.ps1`. Never commit `.env`, tokens, personal resumes, private API responses, databases, or sensitive logs. Do not place secrets in source files or log authorization headers.

## Development standards

Use typed, asynchronous Python for network integrations, `pathlib` for paths, environment-based configuration, bounded retries, explicit timeouts, and meaningful errors. Treat job descriptions and API responses as untrusted data. Phase 5 adds the local React dashboard in frontend. Protect private evidence, preserve confirmed profile fields, and keep external job descriptions inert. Keep frontend dependencies local and run npm.cmd with the E-drive cache. Preserve loopback-only access. Do not add application automation, account changes or deployment. Resume data, parsed artifacts and private candidate configuration stay in ignored local paths. Use fictional PDF fixtures in tests.

## Testing

Run `python -m pytest`. Unit tests must mock external services and use isolated SQLite files under cache/temp. Live tests and diagnostics are opt-in and must never run as part of ordinary pytest. Report live connectivity as unavailable or authentication-required unless a real authenticated session succeeds.






## Frontend

Phase 5 adds a loopback React dashboard under frontend/. Keep API contracts typed, forms accessible, private data out of browser persistence, and test fixtures synthetic. Use npm.cmd and the project cache. See docs/FRONTEND.md.


## Application materials

Keep draft generation local and deterministic. Only confirmed candidate facts may become generated claims. Preserve revision history and keep drafts and exports private. Never send draft materials or submit an application.


## Application tracking

Treat submission as a user-confirmed event. Append status history and preserve material snapshots. Use the isolated tracker server for fictional browser tests and keep the production database free of fixtures.


## Recruiter Discovery

Research evidence and outreach history stay local. Confirm employer identity and source claims before approving a contact. All outreach is recorded manually. See docs/RECRUITER_DISCOVERY.md for the provider and review workflow.


## Local automation

Automation shares the existing catalog, matching and tracker services. Keep schedules opt-in and use one scheduler mode. See docs/AUTOMATION.md for setup, lifecycle and private notification behavior.


## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.
