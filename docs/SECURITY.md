# Local security

Use the default IPv4 loopback binding. Private APIs enforce loopback clients and hosts, expected origins, and no-store. Resume uploads are bounded and use local PDF parsing. Candidate and job text is inert. External URLs open on user action, and CSV export protects leading spreadsheet formulas. Keep .env, databases, backups, OAuth state, resumes, logs and QA artifacts excluded from source control.

OAuth uses the existing Windows DPAPI grant tied to the authorizing Windows user. SQLite, resume PDFs, parsed artifacts, exports and backup copies remain plaintext on disk subject to Windows ACLs. Inspect inherited permissions and restrict the project to the intended account. Windows volume encryption may protect a powered-off disk if already available and approved. This release candidate does not change ACLs, Windows encryption, or execution policy. Windows also manages DPAPI master keys, event logs and optional Task Scheduler metadata.

Threat model: a person with local filesystem access or control of the Windows account can read plaintext files. Avoid exposing loopback through a tunnel or listening on a LAN address. Keep browser downloads on the project drive if that is required.

