# Architecture

The FastAPI status route and opt-in diagnostic share the Python Freehire client. The client uses the official MCP SDK over hosted Streamable HTTP. On Windows, a login command receives the browser's OAuth callback on IPv4 loopback. The SDK owns discovery, PKCE, authorization exchange and refresh. JobPilot persists its own DPAPI-encrypted grant beneath `data/freehire-auth/`.

A search session discovers tool schemas, validates the filter arguments, reads paginated results, and shares full descriptions by slug across detail requests. Transport errors distinguish authentication, throttling, network failures and timeouts. Search results carry MCP or REST provenance. REST is a separate opt-in search path and retains the original MCP failure in its report.

## Eligibility

Catalog metadata is a discovery aid. Read full descriptions before drawing conclusions about minimum experience, academic cutoffs, student status, or compensation.

Future eligibility checks must examine the full description and resolve explicit constraints before assigning match scores. Eligibility and ranking remain outside Phase 1.3.

## Persistent catalog

Phase 2 adds `SearchSession → ingestion planner → normalization → SQLAlchemy repository → SQLite`. The existing OAuth layer and integration routes are shared with the diagnostic. Ingestion records every run, updates jobs by provider and slug, links each job to its discovery runs and records possible cross-source duplicate evidence without automatic merging. New, stale or changed listings get full details. An OS file lock serializes ingestion and vacancy verification across entry points. FastAPI exposes an asynchronous submission endpoint and paginated database reads. Alembic owns versioned database migrations. See [database design](DATABASE.md).


## Candidate and resume pipeline

Phase 3 adds a loopback-only resume/profile API and CLI. Validation and extraction run inside bounded local pypdf subprocesses. SHA-256 keys identify PDF blobs and separate metadata records store the candidate's resume variants. The parser emits section text and evidence. Structured profile edits are explicit and use typed validation. Active-resume evidence supports review without writing extracted values into the profile. Shared profile preferences override search defaults in both ingestion entry points. See [resume parsing](RESUME_PARSING.md).

## Eligibility and matching

Phase 4 adds requirement extraction, local candidate evidence retrieval, mandatory-condition evaluation, preference and vacancy checks, evidence scoring, resume comparison and immutable assessment persistence. The scoring layer cannot change eligibility. Matching is opt-in through the local API or CLI and never initiates ingestion or application actions. See [matching engine](MATCHING_ENGINE.md).

## Local workspace dashboard

Phase 5 adds React and TypeScript under frontend. TanStack Query holds server state and React Router preserves job filters in the URL. The loopback FastAPI dashboard router composes the existing catalog, candidate, and matching services. Read models combine real counts and current assessments. Vite proxies requests during development and FastAPI serves the built assets for production. See [frontend guide](FRONTEND.md).


## Local React dashboard

The Vite development server proxies API calls to loopback FastAPI. The built SPA is served on the FastAPI origin. Dashboard endpoints compose the existing catalog, candidate and matching services, retaining local storage and eligibility rules. See [the frontend guide](FRONTEND.md).


## Application preparation

The private application API composes matching requirements, confirmed profile records and the active resume. A local writer emits a draft and the facts used. Version storage tracks the input fingerprint and preserves saved edits. The assistant can export locally without changing matching decisions. See [the Application Assistant guide](APPLICATION_ASSISTANT.md).


## Career pipeline

The tracker uses a private FastAPI router and transaction-scoped SQLite store. Explicit user events drive status changes. Isolated snapshots preserve application-time catalog and material data. Local reporting produces tasks, analytics and confirmed CSV transfers. See [Application Tracker](APPLICATION_TRACKER.md).


## Recruiter Discovery

Research evidence and outreach history stay local. Confirm employer identity and source claims before approving a contact. All outreach is recorded manually. See docs/RECRUITER_DISCOVERY.md for the provider and review workflow.


## Local automation

Automation shares the existing catalog, matching and tracker services. Keep schedules opt-in and use one scheduler mode. See docs/AUTOMATION.md for setup, lifecycle and private notification behavior.


## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.

## Smart Job Source Importer (Schema 0008)

`backend/app/importers/` implements an extensible `SourceParser` protocol (`SpreadsheetParser` for formula-safe `.xlsx`/`.csv` extraction without executing formulas or macros), centralized SSRF/size/rate-limited outbound HTTP (`SafeHttpClient`), public ATS/portal discovery (`Greenhouse`, `Lever`, `Ashby`, JSON-LD `JobPosting`, and bounded Freehire MCP lookup), evidence-based vacancy verification, and explicit `Tracker` persistence (`schema_v8.py` / `0008_source_importer.py`).
