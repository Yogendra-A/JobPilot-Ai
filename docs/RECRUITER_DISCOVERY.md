# Recruiter Discovery

Open Recruiter Discovery from the sidebar or a catalog job, recommendation, review item, Application Assistant or linked application. Choose a stored job with a catalog employer. Discover contacts records a manual research run and offers targeted, clickable queries. Open official sources, check the employer identity, and record the source URL and relevant excerpt. Queries are research aids and never count as contacts.

## Providers

The manual provider supplies targeted queries without a subscription or server-side web retrieval. The Freehire employer lookup uses the existing standalone MCP transport and its timeouts. It checks the live get_company schema and submits only the stored employer slug. It accepts metadata only when the returned slug and employer name agree with the selected catalog employer. It records failures and keeps manual research available.

The exposed Freehire schemas advertise get_company, search_companies and get_job. Company tools describe employer names, slugs, Freehire profile URLs and counts. The company detail also advertises industries, headquarters country and a tagline. The job tool advertises source, employer application URL, application requirements and applicant tracking system. These schemas do not establish official employer websites, careers pages, published recruiter addresses or individual vacancy responsibility. The standalone live registry attempt timed out. A separate read-only Rubrik MCP lookup also failed at transport. No account-changing tools were called.

## Evidence and approval

Use official company pages or permitted professional sources. Enter the observed role, employer and source excerpt. Professional email entries need explicit publication for relevant business or recruitment and must appear in the supplied excerpt. Employer names are compared to the job's company record. Different names are flagged for review, including possible aliases. Add corrected evidence and dismiss an outdated candidate to preserve the original record. Duplicate profile URLs, emails or employer and name combinations are flagged for review. Candidates are never merged automatically.

User confirmation means the user reviewed the evidence. It does not establish responsibility for the vacancy. Evidence age defaults to 30 days. The job contact API accepts freshness_days for display. Contact drafts require approval verified within 30 days. A user can re-review a source to refresh confirmation.

The deterministic relevance score adds up to 100 points. Reviewed identity contributes 30, recruiting role 25, early-career relevance 15, department overlap 10, location overlap 5 and supplied job-specific evidence 15. The score describes evidence alignment.

## Outreach and storage

Approve a contact before linking it to an application for the same catalog job. The tracker stores a contact snapshot with a research reference and records the link in its timeline. Manual outreach events require explicit confirmation and also appear on linked application timelines. The contact detail and Application Assistant handoff display previous outreach. Eight deterministic draft styles cover connection requests, introductions, referrals, recruiting email, follow-up and thanks. Relevant skill claims require confirmed candidate profile skills and overlap with stored catalog skills. Drafts are editable and copyable previews. They do not create a version in the separate application-draft history.

Revision 0006 adds recruitment_research for company evidence, contact candidates, runs and outreach events. Records stay in the existing SQLite database. No browser storage is used for contact data. Private routes enforce loopback, reject unexpected origins and return no-store. URLs are HTTP or HTTPS, with no embedded credentials. The backend performs no arbitrary webpage fetch, redirect following or script execution. Opening an external source or search is a user action.

## API

- GET /api/research/providers and GET /api/research/runs
- GET and POST /api/research/companies/{company_id}
- GET and POST /api/research/jobs/{job_id}/contacts
- POST /api/research/jobs/{job_id}/discover and /freehire
- GET /api/research/contacts/{id}
- POST /api/research/contacts/{id}/approve, /dismiss, /link, /outreach and /draft

## Acceptance

Run pytest and the frontend test command, then build the dashboard. For browser acceptance, run the existing isolated tracker server with a new run name and execute node frontend/scripts/research-smoke.mjs. The harness requires the isolated fixture before writing. Real employer evidence is independent of the fictional QA data.



## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.
