# Everyday use

Set up the project virtual environment and dependencies using the README. Build the dashboard once with scripts/jobpilot.cmd build. Double-click Start-JobPilot.cmd to start JobPilot and open http://127.0.0.1:8000. Keep the launcher window open and press Ctrl+C there to stop. An open browser tab can be closed independently. The launcher log is logs/launcher.log.

Use Job Explorer or Overview to start a search. Review Recommendations and Manual Review separately. Job details show employer language and matching evidence. Review Candidate Profile to confirm extracted fields you can verify. Use Resumes to manage PDFs and choose the relevant version. Prepare materials in Application Assistant, review the text, and open the official application URL yourself. In Applications, confirm submission only after it happened. Store assessments, interview rounds and follow-ups on the tracked application.

Use Recruiter Discovery to save and review public evidence. Open external sources yourself. Approved contact drafts can be edited and saved as versions. Keep track of outreach only after it occurred. Automated named-contact discovery is unavailable.

For schedules, use Start-JobPilot.cmd --scheduler inapp in a terminal, then enable a preset in Automation. Notification Center shows local reminders and search results. Use one scheduling mode. See [automation](AUTOMATION.md), [backup and restore](BACKUP_RESTORE.md), and [troubleshooting](TROUBLESHOOTING.md).


For a new workspace, initialize the SQLite database before using the launcher with .\.venv\Scripts\python.exe -m backend.scripts.job_catalog migrate. To create a shortcut yourself, use File Explorer's Create shortcut action on Start-JobPilot.cmd and move the shortcut to your desktop. The launcher resolves the project from its own path.
