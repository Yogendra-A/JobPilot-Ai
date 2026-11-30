# Local matching engine

JobPilot evaluates the full stored job description, structured Freehire requirements, confirmed profile values, and active resume evidence. Evaluation and ranking run locally. Role names, technologies and evidence remain editable independently of the rules. No external model or embedding is required.

## Requirements and outcomes

The extractor scans qualification headings and explicit clauses. It records the type, normalized value, original text, evidence snippet, source, priority, confidence and ambiguity. It recognizes minimum and maximum experience, fresher and internship wording, graduation cohorts, student status, degrees, disciplines, academic cutoffs, credentials, skill lists, location and country restrictions, work authorization, joining and application dates, internship duration and compensation. The full description and structured lists both contribute. Catalog skills can support scoring when no explicit skill list is recognized. Catalog tags do not establish mandatory skill requirements.

Preferred terms remain preferred, including explicit statements that a qualification is optional. Recognized skill groups support AND and OR. Mixed conjunctions, unclear qualifiers, and unsupported alternatives enter review. Ambiguous dates, unsupported conditions and missing full descriptions remain visible. For an engineering CGPA above 4 with no explicit scale the extractor records an inferred 10-point scale and medium confidence. Scores on incompatible or unknown scales are reviewed. Academic percentages use separate confirmed evidence.

Each requirement is `PASS`, `FAIL`, `UNKNOWN` or `NOT_APPLICABLE`. A mandatory `FAIL` grounded in confirmed data makes the result `INELIGIBLE`. Otherwise material uncertainty gives `NEEDS_REVIEW`. An `ELIGIBLE` result means the recognized mandatory conditions are satisfied. It does not predict a hiring decision. Skills documented in a resume can support a positive match with their original verification state. Unmentioned skills remain unknown. An explicitly confirmed absence can fail a skill group only when every alternative in the group is absent.

Confirmed work intervals are unioned to avoid double counting. Full-time professional requirements count confirmed full-time work, with internship included only when the employer permits it. Generic work can count verified contract or part-time records. A closed upper bound requires a confirmed fresher declaration or an explicitly complete work history. Month-only dates produce lower and upper duration bounds. Academic and personal project dates do not count as employment. If the employer allows project equivalence, insufficient work stays open for review where that alternative may apply.

## Preferences and vacancy quality

Location preferences, work modes, employment type, pay, relocation and internship duration are evaluated separately from employer restrictions. Remote eligibility requires actual recorded country coverage or confirmed residence where applicable. Preference for India alone can identify a location mismatch but cannot establish legal work authorization. Missing salary remains undisclosed. The default paid-internship preference flags explicitly unpaid internships. Configure an override through candidate preferences.

Closed and expired jobs produce `SKIP`. A missing or stale vacancy verification, refreshed date or ghost indicator triggers review. These are catalog quality signals and do not establish fraud. Only current, eligible, open, preference-aligned `PRIORITIZE` results appear in default recommendations. Use `?review=true` for the separate review queue.

## Skills, projects and scores

Aliases come from `config/skill_aliases.json`. Related technologies are listed separately and receive zero exact-match credit. Configurable weights in `config/matching_rules.json` default to 35% technical skills, 25% projects, 20% experience alignment, 15% role relevance and 5% preferred qualifications. All five weights must total 100.

- Skills use the average share of supported AND groups across recognized requirements. An OR group needs one documented alternative.
- Projects use the greatest documented technology overlap with the job topics. A heuristic project heading or section is marked unverified and carries its resume ID and page. Project relevance never supplies employment months.
- Experience uses the share of comparable conditions supported. Role uses full credit for a listed title token match and partial credit for a matching configured role family.
- Preferred qualifications use the share supported. Missing but applicable evidence gets zero points. A genuinely non-applicable component is excluded from the denominator.

The overall score is the sum of each component score multiplied by its configured weight and divided by the applicable weight total. The response shows each contribution and its basis. If the job lacks enough comparable detail the score is null. Bands start at 85 for Excellent, 70 for Strong and 55 for Moderate. Scores are evidence-alignment measures and have no effect on hard failures.

Each active parsed resume gets a separate score from its own documented skills, project topics, role associations and experience section. The result shows the selected version, alternative score and missing skill groups. Skipped jobs retain variant scores for inspection. No resume is selected for active use on a skipped job.

## Persistence and privacy

Revision 0003 stores runs, assessment versions and per-run job links. It records the description SHA-256, profile and resume fingerprints, rule digest and version, algorithm version, structured outcomes and explanations. An assessment remains current only when these inputs and vacancy/deadline freshness states match. A rerun reuses the exact assessment. Current results exclude stale assessments from recommendations. See [database design](DATABASE.md).

The matching endpoints use the existing loopback-only route guard and no-store responses. The engine reads project/resume text locally and stores compact evidence references and project/skill metadata. Raw candidate snippets and contacts are excluded from match results. SQLite assessments remain private local data. The job description is parsed as data. No user or Freehire account changes occur during evaluation.

## Commands on Windows

```powershell
Set-Location E:\Projects\JobPilot-AI
.\.venv\Scripts\python.exe -m backend.scripts.job_catalog migrate
.\.venv\Scripts\python.exe -m backend.scripts.matching validate-profile
.\.venv\Scripts\python.exe -m backend.scripts.matching requirements 3
.\.venv\Scripts\python.exe -m backend.scripts.matching evaluate 3
.\.venv\Scripts\python.exe -m backend.scripts.matching evaluate-all
.\.venv\Scripts\python.exe -m backend.scripts.matching recommendations
.\.venv\Scripts\python.exe -m backend.scripts.matching explain 3
.\.venv\Scripts\python.exe -m backend.scripts.matching ineligible
.\.venv\Scripts\python.exe -m backend.scripts.matching review
.\.venv\Scripts\python.exe -m backend.scripts.matching resume 3
.\.venv\Scripts\python.exe -m backend.scripts.matching stale
.\.venv\Scripts\python.exe -m backend.scripts.matching stats
.\.venv\Scripts\python.exe -m backend.scripts.matching runs
.\.venv\Scripts\python.exe -m backend.scripts.matching_benchmark
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

`POST /api/matches/evaluate` accepts `{"job_id":3}`. `POST /api/matches/evaluate-all` synchronously evaluates up to 200 jobs. Use the CLI for larger batches. Read through `GET /api/matches`, `/api/matches/stats`, `/api/matches/{job_id}`, `/api/jobs/{job_id}/requirements`, `/api/jobs/{job_id}/match`, `/api/recommendations` and `/api/match-runs`. Filters include eligibility, score bounds, company, role, location, resume ID, vacancy status, reality, fake freshness, staleness and manual review. The stale command reuses unchanged assessments and evaluates any changed or missing jobs.

## Evaluation and limitations

The fictional benchmark fixes 40 reference outcomes and written evidence separately from executable matching rules. The references were authored for this project and have no external reviewer. Reported accuracy is regression agreement on those cases. The dataset includes an Unloq-style CGPA failure. The live smoke test separately inspects stored Freehire results and measures elapsed run time. See [verified results](PROGRESS.md).

Unstructured language, compound conditions, unusual dates, unrecognized skills and unusual resume layouts can yield incomplete evidence. A candidate may need to confirm graduation status, work eligibility, certifications and individual project entries before material uncertainty can be resolved. No inferred percent conversions, professional time from projects, or semantic matches are used.



## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.
