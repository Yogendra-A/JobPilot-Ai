# JobPilot catalog database

The SQLite database is `E:\Projects\JobPilot-AI\data\database\jobpilot.db`. It uses SQLAlchemy 2.x Core and Alembic. SQLite foreign keys, WAL mode, and a ten-second busy timeout are enabled. The WAL, shared-memory files and ingestion lock live beside the database and are ignored by Git.

## Tables and relationships

| Table | Identity and relationships | Contents |
|---|---|---|
| `companies` | Internal ID, unique Freehire company slug when present, unique identity key | Display and normalized names, trusted website if supplied, timestamps |
| `jobs` | Internal ID, unique `(provider, freehire_slug)`, nullable company foreign key | Catalog and integration provenance, title, original and normalized location, advertised compensation, full description, structured requirements, posting and observation times, vacancy and freshness signals |
| `search_runs` | Internal ID returned by the CLI and ingestion endpoint | Effective search configuration, per-query totals and offsets through paging metrics, status and counters, ignored parameters, logical MCP request count, duration and sanitized errors |
| `job_discoveries` | Composite primary key `(job_id, run_id)`, foreign keys to jobs and runs | Local discovery time and zero-based query indexes within the run |
| `duplicate_candidates` | Ordered pair of job foreign keys, unique composite primary key | Evidence type and first flagged timestamp for current potential matches |

Indexed columns include normalized title and company name, company foreign key, posting and discovery dates, vacancy, employment, seniority, work mode, catalog source, freshness fields, run status, and duplicate evidence. Text substring filters run in SQLite. Leading-wildcard searches may scan matching rows. Job detail includes discovery run IDs and current duplicate flags.

## Identity and normalization

One Freehire slug maps to one job for that provider regardless of how many queries find it. Existing rows retain the local discovery timestamp and prior full detail when a preview has no replacement. A known company slug identifies the company. An unambiguous normalized name can link a slugless record or adopt a slug for a prior slugless company. Different known slugs keep separate company identities.

Potential duplicates remain separate job rows. A direct application URL signal removes known tracking parameters, keeps job-identifying parameters and excludes Freehire redirects and generic careers URLs. The other signal requires company name, title and location to match along with the SHA-256 fingerprint of a substantial normalized description. These signals can miss syndicated listings or flag shared descriptions. They are review evidence.

Dates are stored as fixed-width UTC RFC3339 strings for reliable ordering. Countries are normalized from supplied codes. Remote India requires explicit `IN` coverage and remote work mode. City aliases normalize to a common value, including Bangalore and Bengaluru. Salary values keep their reported currency and period. Freehire's current search and detail schemas have no trusted company-website field, so website remains null for current ingestion.

## Migration and retention

Run `python -m backend.scripts.job_catalog migrate` with the project interpreter. The API and CLI also migrate on first database use. Alembic records revision `0001` in `alembic_version`; the initial metadata snapshot in `schema_v1.py` must stay immutable. Add later revisions rather than editing it. Back up the database before upgrading an established installation. For a consistent SQLite backup, stop writers or use SQLite's backup API.

Jobs, company records and run history are retained indefinitely during Phase 2. Closed jobs retain their description and discovery history. Vacancies are changed only by explicit Freehire signals. A job absent from a later search is not automatically closed. A separate CLI command checks stored jobs in least-recently-verified order. No purge runs automatically.

## Run accounting

A run contains one or more title/geography queries. The API returns HTTP 202 with a run ID; poll `/api/search-runs/{run_id}`. An OS-backed file lock serializes API, CLI ingestion and CLI vacancy checks against the same SQLite file. It is released on process exit. A subsequent ingestion marks an abandoned queued or running row interrupted. Stored discoveries committed before interruption remain available.

- `retrieved` counts raw search rows, including overlapping, excluded and malformed records.
- `inserted` and `updated` count unique persisted jobs in that run. `duplicates` counts additional eligible observations of a slug and first observations of existing jobs. It can overlap with `updated`.
- `excluded` counts rows from pages with ignored filters or rows that fail the geography guard. `failed` counts malformed identifiers and failed job-detail records. A failed detail can still produce a persisted preview.
- `request_failures` counts failed logical requests after transport retries. `api_requests` counts logical MCP operations, including discovery and profile, and excludes HTTP handshakes and retry attempts.
- A single-query run reports its total directly. Multi-query runs retain query-level totals and lower-bound flags because overlap prevents calculating a global unique total. `capped` indicates that paging stopped at the configured limit with possible remaining records.
- Ignored search filters mark the run degraded and that page is discarded. Previously accepted pages can still be ingested. Network or detail failures can produce a partial run. Vacancy batch failures preserve prior vacancy statuses.

This is a local application catalog. API reads are intended for localhost and full job descriptions are untrusted text. Ghost and test-like indicators are review signals.

## Candidate profile and resume revision 0002

| Table | Keys and purpose |
|---|---|
| `candidate_profiles` | Singleton candidate ID 1 with typed, validated JSON for the editable profile, shared preference overrides and field provenance |
| `resume_blobs` | SHA-256 primary key and unique storage key, with file sizes |
| `resumes` | Immutable autoincrementing ID doubles as the version number. Indexed candidate ID, SHA-256 and resume type. Records metadata, status, page count, timestamps and parsed artifact key. |
| `resume_evidence` | Indexed source resume and field. Unique resume plus evidence fingerprint. Cascades on deleting a resume. |

Candidate profile collections support personal details, education, separate professional experience and projects, normalized skills, certifications and hackathons. The profile does not duplicate resume blobs or raw page text. Profile edits keep evidence IDs and source IDs as provenance, with confirmed values independent of the source's retention.

Revision 0002 only adds tables. The Phase 1 grant and Phase 2 schema are unchanged. Links between resume versions and blobs let multiple versions intentionally share the same PDF. SQLite transactions serialize writes. Parsed artifacts use generated keys and commit their database link only after the file is written. See [resume parsing](RESUME_PARSING.md) for retention and deletion behavior.

## Assessment revision 0003

| Table | Keys and purpose |
|---|---|
| `match_runs` | Run ID, input versions, start/completion status, timing and counters |
| `match_assessments` | Unique job ID plus input fingerprint, immutable assessment metadata and JSON requirement, evidence, scoring and resume outcomes |
| `match_run_jobs` | Composite run and job key with assessment foreign key and evaluated/reused indicator |

The current view derives staleness from the job description and relevant metadata, candidate profile version, active resume metadata and parsed evidence, rule digest, and vacancy or deadline freshness state. Changes create a new assessment on demand. Existing versions remain for local history. Assessment tables reference jobs but leave all catalog and candidate rows untouched during migration. Assessment explanations and evidence are private and inherit the database retention and access rules.


## Application draft revision 0004

The application_drafts table identifies a job and draft family. The application_draft_versions table is keyed by draft ID and version and stores generated and edited text, candidate and resume hashes, generation settings, evidence, warnings, status and timestamps. A deleted draft cascades to its versions. Deleting a resume retains draft history and marks it stale. Exports are separate ignored files retained until removed locally.


## Application tracker revision 0005

Revision 0005 adds tracked_applications, application_timeline, application_records and application_tracker_settings. Applications index catalog ID, duplicate identity, status, source, company, submission date and archive state. Related validated payloads store stages, follow-ups, contacts and linked materials with an application foreign key. Timeline records are append-only. Submission snapshots preserve selected resume metadata and linked draft versions. Draft snapshots survive original draft deletion.


## Recruiter Discovery

Research evidence and outreach history stay local. Confirm employer identity and source claims before approving a contact. All outreach is recorded manually. See docs/RECRUITER_DISCOVERY.md for the provider and review workflow.


## Local automation

Automation shares the existing catalog, matching and tracker services. Keep schedules opt-in and use one scheduler mode. See docs/AUTOMATION.md for setup, lifecycle and private notification behavior.


## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.
