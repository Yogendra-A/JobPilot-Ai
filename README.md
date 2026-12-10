# JobPilot AI

JobPilot is a local-first career intelligence workspace for discovering jobs, reviewing eligibility, preparing applications, and keeping track of what happens next.

Job searches often spread requirements, resumes, application notes, and follow-ups across separate tools. JobPilot brings them into one local workspace and makes it possible to inspect the evidence behind every recommendation.

## What it does

| Workflow | Capability |
|---|---|
| Discovery | Freehire MCP search, pagination, SQLite catalog, duplicate detection and vacancy checks |
| Eligibility | Deterministic requirement extraction, hard eligibility gates, preference matching, score explanations and resume recommendations |
| Resumes | Local PDF parsing, versioned resumes, editable candidate profile and explicit evidence confirmation |
| Application Assistant | Deterministic, evidence-grounded templates, draft revisions and local exports |
| Applications | Kanban and table views, submission confirmation, timelines, assessments, interviews and follow-ups |
| Recruiter Discovery | Manual public-source research, contact review and versioned outreach drafts |
| Automation | Opt-in discovery and reminder schedules, run history, digests and in-app notifications |

## Screenshots

All screenshots use fictional demonstration data from an isolated database.

![Overview dashboard using fictional data](docs/assets/screenshots/overview.jpg)

[Job Explorer](docs/assets/screenshots/job-explorer.jpg) · [Eligibility details](docs/assets/screenshots/eligibility.jpg) · [Application Assistant](docs/assets/screenshots/application-assistant.jpg) · [Application Tracker](docs/assets/screenshots/application-tracker.jpg) · [Recruiter Discovery](docs/assets/screenshots/recruiter-discovery.jpg) · [Automation](docs/assets/screenshots/automation.jpg)

## Architecture

~~~mermaid
flowchart LR
  UI["React dashboard"] --> API["FastAPI on loopback"]
  CLI["CLI and opt-in scheduling"] --> Services["Shared Python services"]
  API --> Services
  Services --> DB["SQLite and Alembic"]
  Services --> PDF["Local resume evidence"]
  Services --> MCP["Freehire MCP over Streamable HTTP"]
  Auth["OAuth with PKCE and Windows DPAPI"] --> MCP
  Services --> Review["Eligibility, drafts, tracking and notifications"]
~~~

**Stack:** Python 3.14, FastAPI, SQLAlchemy, Alembic, SQLite, the official Python MCP SDK, pypdf, React, TypeScript, Vite, Tailwind CSS, TanStack Query and Playwright.

Freehire authorization is independent of Codex. The Python application uses hosted MCP and OAuth with PKCE. Windows DPAPI protects the grant for the authorizing account. Discovery normalizes and deduplicates listings before persisting them. The engine evaluates employer requirements separately from preference and match scores. Hard eligibility failures cannot be overridden by a score. Application text is generated locally with templates, using confirmed profile evidence.

## Install and run on Windows

Use Python 3.14 and Node.js 24 with npm. From a PowerShell terminal in your checkout:

~~~powershell
py -3.14 -m venv .venv
$env:PIP_CACHE_DIR = "$PWD/cache/pip"
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\scripts\jobpilot.cmd install
.\scripts\jobpilot.cmd build
.\.venv\Scripts\python.exe -m backend.scripts.job_catalog migrate
.\Start-JobPilot.cmd
~~~

Open **http://127.0.0.1:8000** if the launcher does not open a tab. Stop it with Ctrl+C in the launcher window. Paths resolve from your checkout. You can use the dashboard with a new local database before importing your own PDFs or authorizing Freehire.

Copy the settings you need from .env.example into an ignored .env. To authorize job discovery with your own Freehire account, run:

~~~powershell
.\.venv\Scripts\python.exe -m backend.scripts.freehire_diagnostics --login
~~~

Use the separate [Freehire setup guide](docs/FREEHIRE_INTEGRATION.md) for authorization recovery and supported filters. Scheduling is opt-in. [Automation guide](docs/AUTOMATION.md)

## Test and inspect

~~~powershell
$env:TEMP = "$PWD/cache/temp"
$env:TMP = $env:TEMP
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m pip check
.\scripts\jobpilot.cmd test
npm.cmd --prefix frontend run check
npm.cmd --prefix frontend run lint
.\scripts\jobpilot.cmd build
~~~

Release verification passed **188 backend tests and 21 frontend tests**. CI uses isolated fixtures and does not use a personal Freehire grant. To reproduce the screenshots, run the isolated fixture server with a new run name, then run the browser capture from a second terminal:

~~~powershell
.\.venv\Scripts\python.exe -m backend.scripts.tracker_smoke_server --run PortfolioDemo
node frontend/scripts/portfolio-smoke.mjs
~~~

## Project structure

- **backend/app** contains APIs and domain services.
- **backend/migrations** contains the SQLite schema history.
- **backend/scripts** contains local CLIs and opt-in diagnostics.
- **backend/tests** contains isolated and fictional fixtures.
- **frontend** contains the dashboard, lockfile and browser smoke scripts.
- **docs** contains setup, architecture and operational guides.

## Smart Job Source Importer

Upload `.xlsx` or `.csv` company lists on the **Job Sources** (`/sources`) page to preview extracted company names, careers URLs, and ATS boards (`Greenhouse`, `Lever`, `Ashby`) with row-level provenance and duplicate detection. Discover active openings with SSRF-safe outbound HTTP, evidence-based vacancy verification, local eligibility matching, and explicit user-approved saving to the Application Tracker. HiringAnt remains manual-only and excluded from watchlist discovery.

## Privacy and limitations

The dashboard binds to loopback. Private routes check origins and disable caching. SQLite, PDFs and backups remain local plaintext subject to filesystem permissions. OAuth grants, private candidate files, logs and reports are excluded from Git. [Security](docs/SECURITY.md) · [Backup and restore](docs/BACKUP_RESTORE.md)

This v1.0.0 release is a local-first workspace. Documented limitations:
- Live OAuth refresh has not been naturally observed.
- Unattended scheduled execution remains disabled and unverified.
- HiringAnt is manual-only and transient.
- Unsupported career portals may return unverified or inaccessible results.
- Matching benchmark results do not guarantee perfect real-world accuracy.

Application submission and outreach are explicit user actions. [User guide](docs/USER_GUIDE.md) · [Final audit](docs/FINAL_AUDIT.md) · [Release notes](docs/RELEASE_NOTES.md)

