# Backup and restore

Backups use the SQLite online backup API and are verified for SQLite integrity, foreign keys and Alembic revision. Snapshots stay under ignored data/backups on E:. The database stores private profile, resume metadata, application history, draft text and research. Resume PDFs, parsed resume artifacts, draft exports and OAuth grants remain separate. A database snapshot alone cannot reconstruct missing resume files. Keep separate private copies of those files if needed.

    .\.venv\Scripts\python.exe -m backend.scripts.backup create
    .\.venv\Scripts\python.exe -m backend.scripts.backup list
    .\.venv\Scripts\python.exe -m backend.scripts.backup verify --name BACKUP.db
    .\.venv\Scripts\python.exe -m backend.scripts.backup preview --name BACKUP.db
    .\.venv\Scripts\python.exe -m backend.scripts.backup restore --name BACKUP.db --confirm BACKUP.db

Replace BACKUP.db with an exact filename from list. Restore replaces all catalog, candidate and application rows with the recorded snapshot. Close the dashboard and stop all independent database jobs, including optional Windows tasks. Managed-server and ingestion locks provide additional checks. Restore requires the same Alembic revision and creates a pre-restore copy. Reopen JobPilot and verify your resume paths after restoration. Optional create --keep N prunes older snapshots after verification. Without it, snapshots are retained.

Backups inherit the workspace directory's Windows ACL. Review this folder with File Explorer's Security tab or Get-Acl. Store copies only on a trusted, restricted disk. The backup format is a plaintext SQLite database.

