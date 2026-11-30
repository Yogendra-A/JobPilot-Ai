# Troubleshooting

- Startup or port conflict. Check logs/launcher.log, verify the workspace build, and close the process using port 8000 if it is yours. A healthy JobPilot instance is reused by the launcher.
- Freehire timeout. Retry a bounded search later. Consult the linked search run for timeouts, partial results and capped pagination.
- Authorization expired. Use the existing diagnostic with --login from the README only when the connection reports an authorization error. Keep the OAuth grant intact to observe natural refresh. Run a bounded search when the grant expires naturally and record only sanitized status. A successful authenticated request alone does not establish a refresh.
- Zero recommendations. Open Manual Review and Skipped Jobs. Confirm missing qualifications only when you can substantiate them. Use Job Explorer for broader research.
- Missing reminders. Confirm the selected scheduler is running, the schedule is enabled, and the computer is awake. Test with Run Now. A completed or archived task is excluded by design.
- Restore blocked. Close JobPilot, independent commands and scheduled runners before retrying. See [backup and restore](BACKUP_RESTORE.md).

