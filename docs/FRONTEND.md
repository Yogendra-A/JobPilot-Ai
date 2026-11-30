# Dashboard

The React and TypeScript app lives in `frontend`. Vite serves loopback development traffic and proxies `/api` to FastAPI. The production build is served by FastAPI on the same origin. React Router handles navigation, TanStack Query manages server state, and job filters are carried in the URL. The sidebar is collapsible and the light and dark themes use shared CSS tokens. Only the theme choice is written to browser local storage.

## Start and test on Windows

Run from the project root after setting up the existing Python virtual environment.

```powershell
.\scripts\jobpilot.cmd install
.\scripts\jobpilot.cmd build
.\scripts\jobpilot.cmd serve
```

Open http://127.0.0.1:8000 and press Ctrl+C in the serving terminal to stop. For development, open two terminals and run `.\scripts\jobpilot.cmd backend` and `.\scripts\jobpilot.cmd frontend`. Open http://127.0.0.1:5173. Where scripts are enabled, `.\scripts\start-jobpilot.ps1` starts both services. The scripts use npm.cmd and workspace-local caches.

```powershell
.\scripts\jobpilot.cmd test
npm.cmd --prefix frontend run check
npm.cmd --prefix frontend run lint
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m pip check
```

For the opt-in Edge smoke test, set `JOBPILOT_URL` to the running dashboard and execute `node frontend/scripts/smoke.mjs`. Add `--live-search` to authorize a bounded MCP search and evaluation. Screenshots and browser profile go under ignored `cache/temp/jobpilot-browser`. Set `JOBPILOT_EDGE` for a different local Edge executable.

## Workflows and API

Overview renders catalog, matching, profile completeness and search history from FastAPI. Job Explorer uses server-side filters, sorting and pagination. Job details include plain-text external descriptions and assessment evidence. Recommendations come from the current backend assessment policy. Manual Review and Skipped Jobs retain distinct reason filters and explanations.

Find Jobs starts a persisted ingestion run and polls every two seconds until completion. Page caps, lower-bound totals, ignored filters and failures are displayed as reported. You can request evaluation after a search or independently. Vacancy verification is separately initiated. Search History links a run to discoveries. The existing provider configuration supports 3, 7, 14 and 30 days; it does not currently support a 24-hour preset in this workflow. REST fallback is diagnostic-only for this flow.

Resumes exposes stored versions, local upload, parsing, evidence and confirmed deletion. Candidate Profile uses existing profile and preference APIs, with the dashboard evidence endpoint for review. Settings displays the integration and supported configuration and offers validated changes where provided by the backend.

The typed API client is in `frontend/src/api.ts`. The app uses the existing `/api/jobs`, `/api/search-runs`, `/api/matches`, `/api/recommendations`, `/api/profile`, `/api/resumes` and integration endpoints. The `/api/dashboard` router adds overview, match-aware job filtering, decision lists, profile evidence, settings and vacancy verification.

Private responses use loopback checks and no-store headers. Browser API writes reject unexpected origins. The workspace never serves the resume directory or exposes OAuth grants. Application links open only on click and are limited to HTTP and HTTPS. External descriptions are rendered as text. Windows and Edge can maintain OS-managed service state outside the workspace.

## Application Assistant

The Application Assistant is available from the sidebar and stored job details. The assistant and Recharts-based overview use separate lazy route chunks. The typed workspace keeps unsaved text in React state and uses server-side draft versions for persistence. See [the Application Assistant guide](APPLICATION_ASSISTANT.md).


## Career pipeline

Applications provides a lazy-loaded board, table and detail workspace, including accessible status controls, dated tasks, charts-free analytics and manual CSV import and export. Workflow guidance and browser verification are in [Application Tracker](APPLICATION_TRACKER.md).


## Recruiter Discovery

Research evidence and outreach history stay local. Confirm employer identity and source claims before approving a contact. All outreach is recorded manually. See docs/RECRUITER_DISCOVERY.md for the provider and review workflow.


## Local automation

Automation shares the existing catalog, matching and tracker services. Keep schedules opt-in and use one scheduler mode. See docs/AUTOMATION.md for setup, lifecycle and private notification behavior.


## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.
