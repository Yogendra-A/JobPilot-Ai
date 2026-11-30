# Finalization audit

## Search coverage

The opt-in release_search_audit script ran 16 read-only Freehire queries in 57.507 seconds. The audit used one page of up to three results per query and the provider's five-title OR grammar. It covered all 14 configured title groups, 11 title variants, Bengaluru and Bangalore aliases, Chennai, and explicitly India-eligible remote jobs. Exact request parameters, individual totals, and exclusions are in ignored data/reports/release-search-audit.json. There were 31 observations, 23 unique vacancies, eight repeat observations, zero ignored parameters and zero failures. Twenty-one titles appeared within scope on title review, excluding two general or non-software engineering trainee titles. Title relevance does not determine eligibility.

The same city query reported 4, 10, 28 and 47 matches for 3, 7, 14 and 30 days. The three-day repeat without a seniority filter reported 119 matches. Removing the filter changed the pool substantially. The sample does not establish how many additional vacancies are suitable. The defaults retain intern and junior, and a null API override permits optional broader discovery.

## Matching

The updated engine reevaluated 14 stored jobs in 0.443 seconds with zero errors. The results remain 4 ineligible, 10 needing review, and zero eligible. Six jobs appear in Manual Review, and eight are skipped. Mandatory cuts overlapped: three CGPA failures, two graduation-year failures, and one experience failure. Four additional review-status jobs were skipped for preference mismatches. Other recurring blockers include unclear student status or geographic coverage, missing skill or project evidence, and ambiguous qualification text. One sparse listing has an incomplete score. The sampled current assessments showed no vacancy freshness warnings. Preferred language alone does not make a requirement mandatory.

The private candidate review and detailed worksheet stay in local ignored storage. The real-listing sample received no independent labels, so no accuracy or false-eligibility estimate is available.

## Severity and disposition

- High: restricted provider seniority hid part of the discovery pool. The controlled broader query now demonstrates how omission works while preserving matching gates.
- High: offline recovery had no supported workflow. Database-only backup, compatibility preview, confirmation, pre-restore copy and restore locks were implemented.
- Medium: recognized written experience ranges, fresher-only clauses and a benefits heading that carried qualification context forward. Typo handling now recognizes a recurring preference spelling.
- Medium: tracker lane counts reflected the current page. They now show records displayed and database-side filtered totals.
- Medium: outreach drafts were transient. Saved versions now retain evidence provenance and warn when contact evidence changes.
- Open: production schedules remain opt-in, live OAuth refresh remains unobserved, and independent real-world eligibility evaluation remains pending. Managed startup covers the common restore conflict. Stop separately launched writers before any restore.

See the [user guide](USER_GUIDE.md), [security review](SECURITY.md) and [release notes](RELEASE_NOTES.md).


## Verification and release decision

The expanded sample includes 30 full descriptions, 14 from the catalog and 16 fetched for review. No detail requests failed. The engine classified 13 as ineligible and 17 as needing review. The worksheet has zero independent human labels. The 16 additional listings were evaluated without inserting them into the production catalog.

Production remains at Alembic 0007, with 14 jobs, zero tracked applications, zero schedules and zero notifications. Integrity and foreign-key checks passed. The real database snapshot was verified. Restore was exercised on an isolated database, including the pre-restore snapshot and managed-server lock. Independent-process tests verified exclusion and that abrupt exit releases the file lock.

Edge reached all 14 requested pages through the managed launcher, four at mobile width, and verified origin rejection and no-store on five private APIs. Observed route-heading times ranged from 364 to 3,776 ms during the run. Local samples for Overview and jobs APIs were about 19 and 2 ms. The baseline Phase 9 initial JavaScript was 377.04 kB. Finalization retained route splitting and made no claim of statistically measured speedup.

The verdict is release candidate. Independent matching labels, natural OAuth refresh and a normal production scheduled cycle remain pending. No scheduled Windows tasks, external messages or application submissions were created.

Final checks passed with 108 backend and 18 frontend tests. TypeScript, ESLint, pip check and the production build passed. The final Edge rerun reached 14 routes and observed heading times from 148 to 3,941 ms. Initial JavaScript is 378.10 kB. The isolated outreach version persisted after restarting the server.
