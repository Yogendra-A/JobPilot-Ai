# Applications and career pipeline

Open **Applications** for the keyboard-accessible board, table, upcoming work and analytics. Use **New application** for a role found outside Freehire. Use **Track application** from Job Explorer, a catalog listing, Recommendations, Manual Review or the Application Assistant to copy catalog fields and preselect a current recommended resume when available. Catalog and resume metadata remain available in the application record after source edits. Similar entries return a duplicate warning unless you deliberately choose to create a separate record. Entries for distinct openings can share a company and title.

## Submission and status history

| Current status | Normal next statuses |
|---|---|
| SHORTLISTED or PREPARING | Alternate between shortlist and preparation, apply, hold or withdraw |
| APPLIED | Acknowledged, assessment, interview, offer, rejected, hold, no response or withdraw |
| APPLICATION_ACKNOWLEDGED | Assessment, interview, offer, rejected, hold, no response or withdraw |
| ASSESSMENT or INTERVIEW | Move between rounds, offer, rejected, hold, no response or withdraw |
| OFFER | Accepted, rejected, hold or withdraw |
| ON_HOLD | Shortlist, preparation, submitted or employer stages, no response or withdrawal |
| NO_RESPONSE | Acknowledged, assessment, interview, offer, rejected, hold or withdraw |
| ACCEPTED, REJECTED or WITHDRAWN | Use a correction to reopen or change the recorded status |

Submission needs a date and explicit confirmation. An already-submitted application can be entered manually with a historical status. An unsubmitted opportunity can be put on hold or withdrawn. Dates in the future cannot be recorded as submissions. Corrections require a reason and add a new event. Corrections to a mistaken submission can remove the recorded submission date while retaining the audit trail. Generating or exporting a draft, opening a URL and choosing a resume leave submission status unchanged.

The timeline includes UTC recording timestamps, optional event dates, old and new status, notes and linked record identifiers. Status changes, notes, archive actions, schedule changes and linked materials add events. Archive removes an entry from active lists and tasks while keeping the timeline, snapshots and historical counts.

## Assessments, interviews, contacts and reminders

Add one record per round and choose the stage type. Scheduled starts and actual completion times need ISO 8601 with an offset, for example 2026-12-03T10:00:00+05:30. Timestamped values are normalized to UTC and displayed in the stage's IANA time zone, or the tracker's configured zone. Date-only deadlines stay as YYYY-MM-DD and become overdue the following day in their applicable zone. Change the tracker's default, Asia/Kolkata, in Applications → Application analytics. Upcoming work includes open deadlines, pending or overdue stages and follow-ups, and applications without a recorded employer response. Follow-up completion is manual. Time-sensitive counters update on fetch.

Keep separate contacts per application. Enter only contact information you have obtained. Timeline notes and stage instructions render as text. Resume and draft version snapshots are local. Attach drafts by selecting an exact saved version. A submission snapshot records the selected resume and versions linked at submission time. The tracker links back to the original catalog and Assistant for linked roles. Manual roles keep their own description and URL.

## Analytics

Submitted totals, week groups (Monday start), month groups, sources, role categories and locations use applications with a currently recorded and confirmed submission date. Missing categories are shown as unspecified. Archived submissions stay in historical totals. Active processes omit archived and terminal records.

Employer response rate uses submitted applications with a recorded acknowledgement, assessment, interview, offer, acceptance or rejection as the numerator. Interview conversion counts submissions with a recorded interview status, schedule or completion. Both use all confirmed submissions as the denominator, including records without known outcomes. Missing responses are displayed separately and do not mean rejection. Rates appear from five submissions. Average response time uses calendar days from submission to the earliest recorded dated employer-response event when at least three applications have such dates. Unknown dates and negative intervals are excluded. Historical statuses supplied at creation are accepted as user records, while the employer response date remains unknown unless entered as a dated event. Rejections count current rejected submissions. Offers count submissions with an offer or accepted event.

## CSV

The required headers are company,title,source. A minimal template is below.

    company,title,source
    Example Company,Example Role,Referral

The optional headers are status,application_date,location,application_url,description,notes,work_mode,employment_type,role_category,compensation,application_deadline,next_action,next_action_deadline,priority. Statuses use the uppercase values above, dates use YYYY-MM-DD, and timestamped deadlines include a UTC offset. Upload a UTF-8 CSV with up to 500 rows. Preview reports invalid and duplicate rows. Confirm the pending preview and explicitly attest to any historical submissions. Confirmation revalidates in a transaction and leaves existing records untouched. Export is a browser download with formula-injection shielding. It covers application fields, including archived records. Timeline, contacts, stages and private material snapshots are kept in SQLite and are outside the CSV format.

## API and storage

Application reads and writes are restricted to localhost, reject unexpected origins and return no-store. Records stay in the E-drive database. CSV exports are user-controlled browser downloads. Store local copies in the ignored data/applications/exports folder. The tracker does not request external services. User-selected HTTP or HTTPS links open only on click.

- GET and POST /api/applications list or create entries. List supports search, status, source, priority, archive, sorting, limit and offset.
- GET and PATCH /api/applications/{id} read or edit an application. PATCH requires the current revision.
- POST /api/applications/{id}/transition records a status or correction.
- GET /api/applications/{id}/timeline pages event history. POST /api/applications/{id}/notes adds a timeline note.
- POST /api/applications/{id}/stages, /followups and /contacts add related records. PATCH the same route with the related record ID to update a record.
- POST /api/applications/{id}/materials links a draft and exact version.
- GET /api/applications/stats and /tasks provide database-derived summaries and a filtered, paginated task queue.
- GET and PATCH /api/applications/settings read or update the time zone.
- GET /api/applications/export downloads CSV. POST /api/applications/import/preview and /import/confirm perform CSV imports.

Board counts are for the current page. Record volumes are designed for an individual job search. SQLite time-zone data is supplied by the project tzdata package on Windows. Archives and immutable history are retained indefinitely. A backup is needed to move the full record set.

## Isolated acceptance

Build with scripts/jobpilot.cmd build. Start the test-only backend with the project interpreter and a unique run name.

    .\.venv\Scripts\python.exe -m backend.scripts.tracker_smoke_server --run TrackerQA
    node frontend/scripts/tracker-smoke.mjs

Stop and restart the test server with the same run name, then run node frontend/scripts/tracker-smoke.mjs --verify-restart. The test server is bound to 127.0.0.1:8007 and stores fictional records under ignored cache/temp/tracker-smoke. The browser harness checks for the isolated server before writing. Normal startup continues to use the production database.



## Recruiter Discovery

Research evidence and outreach history stay local. Confirm employer identity and source claims before approving a contact. All outreach is recorded manually. See docs/RECRUITER_DISCOVERY.md for the provider and review workflow.


## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.
