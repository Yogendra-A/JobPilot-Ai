# v1.0.0 Release Notes

JobPilot AI v1.0.0 consolidates multi-agent discovery (`Freehire` + manual-only transient `HiringAnt`), schema `0008`, and the **Smart Job Source Importer** (`/sources`) for formula-safe `.xlsx`/`.csv` company list imports, public Greenhouse/Lever/Ashby/career-portal discovery, evidence-based vacancy verification, local eligibility matching, and explicit Application Tracker integration. Verified with 188 backend tests and 21 frontend tests.

## Documented limitations

- Live OAuth refresh has not been naturally observed.
- Unattended scheduled execution remains disabled and unverified.
- HiringAnt is manual-only and transient.
- Unsupported career portals may return unverified or inaccessible results.
- Matching benchmark results do not guarantee perfect real-world accuracy.

---

# Finalization release candidate

Finalization adds a Windows launcher, verified SQLite snapshots and offline restore, restored tracker stage totals, contact-specific outreach version history, and extraction fixes for written experience ranges, fresher-only wording and benefits headings. Search now allows an explicit null seniority override for diagnostic broad discovery.

Release qualification depends on the measured checks in [Final audit](FINAL_AUDIT.md). The application retains its existing version identifier. Automated named-recruiter discovery and field-level encryption remain unavailable, and live OAuth refresh awaits natural expiry.

