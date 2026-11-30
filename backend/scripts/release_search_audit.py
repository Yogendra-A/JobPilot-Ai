"""Opt-in, read-only bounded Freehire coverage audit."""
import asyncio
import json
from time import perf_counter

from backend.app.config import PROJECT_ROOT, get_settings
from backend.app.ingestion import configured_ingestion, search_plan
from backend.app.mcp.freehire_client import FreehireError
from backend.app.mcp.freehire_search import SearchSession, make_client

VARIANTS = ["AI/ML Engineer","GenAI Engineer","AI Engineer Intern","Graduate Engineer Trainee",
            "Junior Software Engineer","Associate Software Engineer","Software Development Engineer",
            "ML Engineering Intern","AI Research Engineer","AI Product Engineer","Junior Python Developer"]


async def audit():
    base = configured_ingestion(page_size=3,max_pages=1)
    plans = search_plan(base)
    variants = search_plan(base.model_copy(update={"roles":VARIANTS}))
    samples = [*plans, *variants, *(plans[0].model_copy(update={"posted_within_days":day}) for day in (7,14,30)),
               plans[0].model_copy(update={"seniority":None})]
    client = SearchSession(make_client(get_settings()),2)
    rows, seen = [], {}
    started = perf_counter()
    try:
        await client.discover()
        await client.get_profile()
    except FreehireError as exc:
        rows.append({"setup_error":str(exc)})
    else:
        for filters in samples:
            tick = perf_counter()
            row = {"parameters":filters.model_dump(exclude_none=True),"page_limit":1}
            try:
                page = await client.search_page(filters,0)
                jobs = page.get("jobs") or []
                slugs = [job.get("slug") for job in jobs if job.get("slug")]
                row.update(total=page.get("total"),lower_bound=page.get("total_is_lower_bound"),
                           retrieved=len(jobs),ignored=page.get("ignored_params") or [],
                           duplicates=sum(slug in seen for slug in slugs))
                seen.update({job["slug"]:{"title":job.get("title"),"company":job.get("company")}
                             for job in jobs if job.get("slug")})
            except FreehireError as exc:
                row["error"] = str(exc)
                rows.append(row)
                break
            row["seconds"] = round(perf_counter()-tick,3)
            rows.append(row)
    report = {"queries":rows,"unique":len(seen),"vacancies":seen,"seconds":round(perf_counter()-started,3)}
    folder = PROJECT_ROOT / "data/reports"
    folder.mkdir(parents=True,exist_ok=True)
    (folder/"release-search-audit.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({"queries":len(rows),"unique":report["unique"],"seconds":report["seconds"],
                      "failures":sum("error" in row or "setup_error" in row for row in rows)}))


if __name__ == "__main__":
    asyncio.run(audit())

