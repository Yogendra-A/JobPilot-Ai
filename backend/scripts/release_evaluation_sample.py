"""Enrich the private real-job evaluation worksheet without modifying the catalog."""
import asyncio
from datetime import datetime, timezone
import json

from backend.app.automation import Automation
from backend.app.config import PROJECT_ROOT, get_settings
from backend.app.job_normalization import normalize_job
from backend.app.jobs_api import get_repository
from backend.app.matching.domain import SkillLexicon
from backend.app.matching.engine import assess
from backend.app.matching.store import MatchStore
from backend.app.mcp.freehire_client import FreehireError
from backend.app.mcp.freehire_search import SearchFilters, SearchSession, make_client
from backend.app.schema_v1 import jobs
from sqlalchemy import select


async def main():
    folder = PROJECT_ROOT/"data/reports"
    audit = json.loads((folder/"release-search-audit.json").read_text(encoding="utf-8"))
    results = json.loads((folder/"release-matching-worksheet.json").read_text(encoding="utf-8"))
    repository = get_repository()
    matcher = MatchStore(Automation(repository).candidate)
    with repository.engine.connect() as db:
        stored = set(db.scalars(select(jobs.c.freehire_slug)))
    session = SearchSession(make_client(get_settings()),2)
    await session.discover()
    await session.get_profile()
    picks = dict.fromkeys(slug for slug in audit["vacancies"] if slug not in stored)
    params = audit["queries"][-1]["parameters"]
    for offset in (3,6):
        try:
            page = await session.search_page(SearchFilters.model_validate(params),offset)
            for row in page.get("jobs") or []:
                if row.get("slug") and row["slug"] not in stored:
                    picks.setdefault(row["slug"],None)
        except FreehireError:
            break
    failures = []
    for slug in list(picks)[:18]:
        if len(results)>=30:
            break
        try:
            detail = await session.get_job(slug)
        except FreehireError as exc:
            failures.append({"slug":slug,"error":str(exc)})
            continue
        listing = normalize_job(detail.data)
        if not listing["description"]:
            failures.append({"slug":slug,"error":"No description."})
            continue
        listing.update(id=slug,company=listing["company_name"],vacancy_status="unknown")
        lexicon = SkillLexicon(matcher.rules,listing["skills"])
        decision = assess(listing,matcher.candidate,matcher.rules,lexicon,datetime.now(timezone.utc))
        results.append({"job_id":slug,"title":listing["title"],"company":listing["company"],
                        "description":listing["description"],"requirements":decision["requirements"],
                        "engine_decision":decision["eligibility"],"expected_decision":None,
                        "disagreement_category":None,"review_notes":None,"independent_review":False})
    report = {"listings":results,"failed_detail_requests":failures,"independent_labels":0}
    (folder/"release-evaluation-sample.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print("real descriptions",len(results),"detail failures",len(failures),"independent labels",0)


if __name__=="__main__":
    asyncio.run(main())

