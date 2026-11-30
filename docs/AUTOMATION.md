# Local automation

Automation uses an asyncio polling loop and persisted SQLite schedule definitions. A dedicated scheduling library was unnecessary for the four recurring task types. The same runner serves Run now, the CLI, the in-app scheduler and optional Windows Task Scheduler. The in-app loop polls every 30 seconds. It stays off until the server is started with JOBPILOT_SCHEDULER=inapp. Presets are disabled until explicitly enabled.

## Start and configure

From E:\Projects\JobPilot-AI in PowerShell:

    $env:JOBPILOT_SCHEDULER='inapp'
    .\scripts\jobpilot.cmd serve

Enable or pause presets in Automation. Define one or more HH:MM times and weekdays numbered Monday 0 to Sunday 6. The default zone is Asia/Kolkata. The scheduler persists UTC deadlines, skips nonexistent DST times, and uses the first occurrence of a repeated clock time. Catch-up runs at most one occurrence per overdue schedule. With catch-up disabled, slots more than two minutes late are skipped. A powered-off computer cannot execute tasks. An interrupted run remains in history and can be retried individually.

    .\.venv\Scripts\python.exe -m backend.scripts.automation schedules
    .\.venv\Scripts\python.exe -m backend.scripts.automation status
    .\.venv\Scripts\python.exe -m backend.scripts.automation discovery --bounded
    .\.venv\Scripts\python.exe -m backend.scripts.automation deadlines
    .\.venv\Scripts\python.exe -m backend.scripts.automation followups
    .\.venv\Scripts\python.exe -m backend.scripts.automation weekly
    .\.venv\Scripts\python.exe -m backend.scripts.automation history
    .\.venv\Scripts\python.exe -m backend.scripts.automation retry --id 1
    .\.venv\Scripts\python.exe -m backend.scripts.automation export --id 1
    .\.venv\Scripts\python.exe -m backend.scripts.automation windows-status

Use validate --definition with a JSON schedule to check syntax. The status API shows whether the in-app coroutine is running. The CLI reports configuration and directs the user to the API for in-app status.

## Discovery, notifications, and reports

Discovery reads the existing search preference configuration and candidate overrides, uses the existing SQLite ingestion lock, and calls the standard MCP search, detail and vacancy workflow. It evaluates up to 200 new, stale or unassessed jobs per run. Search caps, failed requests and skipped match work appear in the run report. The bounded command uses page size two and one page per query. Posting windows remain 3, 7, 14 and 30 days. The existing MCP client classifies auth, timeouts and rate limits. It retries transient requests within its configured limits. There is no special automation OAuth grant or silent REST fallback. Review persistent authorization failures in Settings and authorize manually when necessary.

Recommendation notifications require an open vacancy, current eligible assessment, satisfied preferences and a meaningful score meeting the configurable threshold. Manual review notifications are separate and off by default. A unique key combines job, notification class and description hash. Unchanged descriptions cannot produce duplicate alerts in the same class. The Notification Center supports read, read-all, dismissal and links to local records.

Run reports preserve discovery counters and candidate matches. View the report in the Automation run detail or export literal-text Markdown. CLI exports go to ignored data/reports. Browser exports use the browser's download location. The weekly summary uses the previous seven calendar days, confirmed submissions and recorded tracker activity. It includes all-time conversion denominators from tracker analytics.

The deadline and follow-up runs reuse tracker tasks and exclude completed or inactive records through that service. Timed reminders use configured lead-hour windows and choose the most urgent reached interval. Date-only reminders use the task's calendar day. Overdue reminders are optional. Each task deadline and reminder bucket can notify once. A poll schedule can miss a lead interval when its cadence is longer than the interval. Desktop notifications were deferred to keep delivery local to the browser and avoid another Windows dependency.

## Windows Task Scheduler

Run scripts/automation-task.ps1 -Action Preview to see the command. With explicit approval, Register -Approved creates JobPilot-Local-Automation for the signed-in Windows account. It invokes the project .venv interpreter with -m backend.scripts.automation tick from the project directory every five minutes. Keep the in-app scheduler off for this mode. The task runs as the current interactive user, at limited permission, with no password or wake setting. DPAPI grants belong to the authorizing Windows user. The task can run with the UI closed while Windows is awake and the user is signed in. The script supports Inspect, Disable, Remove and Run. No task registration is required for testing.

## API and persistence

Revision 0007 adds automation_schedules, automation_runs, local_notifications and automation_preferences. Process-level file locks are released by Windows on exit. A separate automation lock serializes orchestration across API and CLI, and the existing ingestion lock also coordinates with manual catalog ingestion. A subsequent tick or run marks orphaned automation history interrupted.

The private API exposes GET /api/automation/status, GET and POST /api/automation/schedules, PATCH /api/automation/schedules/{id}, POST /api/automation/run-now, GET /api/automation/runs and /runs/{id}, POST /api/automation/runs/{id}/retry, GET /api/automation/digests and /digests/{id}/export. The notification routes support GET /api/notifications, PATCH /api/notifications/{id}, POST /api/notifications/read-all and GET or PATCH /api/notifications/settings. Run-now requests wait for the actual result, while history is independently polled. Private routes enforce loopback origins and no-store.

Run pytest for deterministic schedule, lock and reminder fixtures. Edge smoke tests run only against the isolated tracker server using a new run name. Windows owns Task Scheduler metadata, Windows event logs and DPAPI master keys outside workspace storage.



## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.
