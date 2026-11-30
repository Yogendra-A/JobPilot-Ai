# Local resume parsing and candidate profile

## Import and review on Windows

Use your own local PDFs. Prepare an optional ignored config/candidate_profile.local.json for profile initialization, or enter the profile through the dashboard.

```powershell
Set-Location E:\Projects\JobPilot-AI
.\scripts\setup.ps1
.\.venv\Scripts\python.exe -m backend.scripts.job_catalog migrate
.\.venv\Scripts\python.exe -m backend.scripts.candidate profile-init
.\.venv\Scripts\python.exe -m backend.scripts.candidate import ".\data\resumes\AI-ML.pdf" --type AI_ML --name "AI and ML" --version-label v1
.\.venv\Scripts\python.exe -m backend.scripts.candidate import ".\data\resumes\Software-Engineering.pdf" --type SOFTWARE_ENGINEERING --name "Software Engineering" --version-label v1
.\.venv\Scripts\python.exe -m backend.scripts.candidate list
.\.venv\Scripts\python.exe -m backend.scripts.candidate parse 1
.\.venv\Scripts\python.exe -m backend.scripts.candidate parse 2
.\.venv\Scripts\python.exe -m backend.scripts.candidate validate
.\.venv\Scripts\python.exe -m backend.scripts.candidate skills
.\.venv\Scripts\python.exe -m backend.scripts.candidate conflicts
```

Use the IDs returned by `list` in place of 1 and 2 when switching workspaces or importing later versions. Use `parsed <id>` to review original text, normalized text and evidence. Use `show` to review the edited profile. These commands display private data in your terminal. Use `profile-update <json-file>` and `preferences-update <json-file>` with files in an ignored directory such as `cache/temp/`. A successful `profile-init` refuses to run again after profile data has been entered.

There are four resume types, `AI_ML`, `SOFTWARE_ENGINEERING`, `GENERAL`, and `CUSTOM`. The first two provide default role groups. Override the associations with repeated `--role` flags when importing or patch them through the API. The same roles can appear on several versions. Use `--inactive` to exclude a version from combined review. Each import has an immutable version number and an optional label. An exact repeat returns the previous ID by default. Pass `--reuse` only when you intentionally want another metadata version of the same file.

## Parser and evidence

Upload validates the PDF signature, cross-reference structure, password status, page count and maximum file size of 10 MiB. An isolated subprocess using pypdf extracts up to 30 pages and 200,000 text characters, with a 4 MiB decoded page-content limit. The subprocess has a timeout and the application bounds concurrent parser launches. It reads PDF bytes locally and only extracts text. Embedded scripts, URLs and instructions are never executed or fetched. Originals are stored by SHA-256 in `data/resumes/files`. JSON artifacts in `data/resumes/parsed` preserve original page text, normalized text, sections and warnings. Temporary writes use `cache/temp`. [pypdf text extraction](https://pypdf.readthedocs.io/en/6.5.0/user/extract-text.html)

The parser recognizes common headers for summary, education, work experience, internships, projects, skills, certifications, hackathons, achievements and contact information. Deterministic rules recognize explicitly labeled fields and common email, profile URL, education and skills patterns. The raw text stays available for entries the rules cannot confidently split. Complex multi-column layouts and unsupported headings can affect the order or completeness of suggestions. Image-only documents report `needs_ocr` and blank documents report `empty`. Neither causes a profile change. Mixed documents retain available text and indicate unreadable pages. Password-protected and structurally invalid PDFs are rejected.

Suggestions store source resume ID, section, page, evidence text, extraction rule and verification. Profile fields begin blank until supplied or confirmed. Active resumes combine into review groups while keeping separate evidence rows. Different values from multiple active resumes within the same field and entity group create a review conflict. Review grouping is intentionally conservative. Spelling changes, unclear labels and multiple records for one employer can need manual reconciliation. Projects remain distinct from employment. The skill alias file at `config/skill_aliases.json` contains canonical names and explicit aliases. A skill mention carries no proficiency level.

The editable profile is the authoritative record. `PATCH /api/profile` merges personal fields and replaces only the supplied record collections. To confirm a suggestion, submit the intended value and the evidence IDs from a parsed artifact or a review endpoint. The backend checks the evidence matches the submitted field and entity. A correction without evidence is recorded as manual. Re-parsing neither edits the profile nor invalidates unchanged evidence. It can remove obsolete evidence references while keeping confirmed values.

Preferences stored through the profile API or CLI override the shared tracked search defaults for target roles, locations, work modes and employment types. A null override restores the tracked default. One-run ingestion overrides take priority. Compensation, joining availability, relocation, remote eligibility outside the current India scope and internship duration are stored for review and future use. They do not drive scoring or expand current geography.

## Local API

Run `uvicorn backend.app.main:app --host 127.0.0.1 --port 8000` with the project interpreter. The resume and profile routes require a loopback client and host, reject cross-origin browser requests and return no-store responses. They expose no storage keys or absolute server paths. Upload streams the PDF as the request body with `Content-Type: application/pdf`. Use the optional `X-Resume-Metadata` JSON header for `filename`, `name`, `resume_type`, `target_roles`, `active`, `version_label` and `reuse`.

```powershell
$ResumeHeaders = @{ 'X-Resume-Metadata' = '{"filename":"AI-ML.pdf","resume_type":"AI_ML","version_label":"v1"}' }
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/resumes/upload' -ContentType 'application/pdf' -Headers $ResumeHeaders -InFile '.\data\resumes\AI-ML.pdf'
```

Resume routes are `POST /api/resumes/upload`, `GET /api/resumes`, `GET|PATCH|DELETE /api/resumes/{resume_id}`, `POST /api/resumes/{resume_id}/parse`, and `GET /api/resumes/{resume_id}/parsed`. Profile routes are `GET|PATCH /api/profile`, `GET /api/profile/skills`, `/experience`, `/projects`, `/education`, `/conflicts`, and `GET|PATCH /api/profile/preferences` under `/api/profile`.

## Privacy and deletion

Resume text, evidence and the candidate template stay local. PDF contents do not enter application logs. Validation errors return codes and field paths and omit input values. Storage uses fixed, validated keys under the workspace. Files inherit the Windows permissions of their directories. SQLite and resume files are local plaintext, so access to the underlying Windows account, backup or drive can expose them.

Deleting a version removes its record, evidence and parsed artifact. It removes the PDF blob after the last version referencing it is deleted. Curated profile values remain and lose deleted evidence links. `files_removed: false` signals that filesystem cleanup did not fully succeed. Abrupt termination between a filesystem write and a database commit can leave an ignored orphan artifact. Logical deletion provides no secure erasure guarantee for SQLite pages, WAL files, backups or copies. See [database design](DATABASE.md).



## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.
