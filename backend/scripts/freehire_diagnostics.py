"""Opt-in independent authorization and live diagnostics."""
import argparse
import asyncio
import json
from time import perf_counter

from backend.app.config import get_settings
from backend.app.mcp.freehire_client import FreehireAuthenticationError, FreehireError, FreehireUnavailableError
from backend.app.mcp.freehire_oauth import CredentialError, WindowsOAuthStorage, authorize
from backend.app.mcp.freehire_search import SearchFilters, SearchSession, make_client, search_with_fallback


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--login", action="store_true", help="Authorize JobPilot AI in a browser.")
    parser.add_argument("--search", action="store_true", help="Run both India searches, detail, and vacancy status.")
    parser.add_argument("--days", choices=(3, 7, 14, 30), type=int)
    args = parser.parse_args()
    settings = get_settings()
    started = perf_counter()
    try:
        if args.login:
            await authorize(WindowsOAuthStorage(settings.freehire_grant_path), settings.freehire_callback_port)
            print("JobPilot OAuth approval succeeded and the tool list was retrieved.")
            if not args.search:
                return 0
        session = SearchSession(make_client(settings))
        allow_rest = args.search and settings.freehire_allow_rest_fallback and not args.login
        report = {"source": "freehire_mcp"}
        try:
            await session.discover()
            if args.search:
                previous_filters = {
                    "query": 'title:"AI Engineer"', "posted_within_days": 30, "limit": 30,
                    "seniority": ["intern", "junior"], "employment_type": ["full_time", "internship"],
                }
                await session.validate_search(SearchFilters(**previous_filters, cities=["Bengaluru", "Bangalore", "Chennai"]))
                await session.validate_search(SearchFilters(**previous_filters, countries=["IN"], work_mode="remote"), offset=30)
                report["previous_search_filters_validated"] = True
                await session.get_profile()
        except (FreehireAuthenticationError, FreehireUnavailableError) as exc:
            if not allow_rest:
                raise
            report["mcp_failure"] = f"{type(exc).__name__}: {exc}"
        report["tools"] = session.schemas
        if args.search:
            reports = []
            first_slug = None
            for role in ("AI Engineer", "Python Developer"):
                search_start = perf_counter()
                pages = await search_with_fallback(
                    session,
                    SearchFilters(query=f'title:"{role}"', countries=["IN"],
                                  posted_within_days=args.days or settings.freehire_search_days),
                    max_pages=2, allow_rest=allow_rest,
                )
                if pages.jobs and pages.source == "freehire_mcp" and not first_slug:
                    first_slug = pages.jobs[0].slug
                reports.append({
                    "role": role, "source": pages.source, "mcp_failure": pages.mcp_failure,
                    "pages": pages.pages, "total": pages.total, "total_is_lower_bound": pages.total_is_lower_bound,
                    "seconds": round(perf_counter() - search_start, 2),
                    "returned": len(pages.jobs),
                    "jobs": [job.summary for job in pages.jobs[:5]],
                })
            report["searches"] = reports
            sources = {entry["source"] for entry in reports}
            report["source"] = sources.pop() if len(sources) == 1 else "mixed"
            if first_slug:
                detail = (await session.details([first_slug]))[0]
                status = await session.check_jobs_open([first_slug])
                report["detail"] = {"slug": first_slug, "characters": len(detail.description),
                                    "vacancy_status": status}
                path = settings.data_dir / "jobs" / "freehire_mcp_live_detail.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(detail.data, ensure_ascii=False, indent=2), encoding="utf-8")
                report["detail"]["saved"] = str(path)
            else:
                report["detail"] = "No MCP search hits available for MCP detail or vacancy verification."
        report["seconds"] = round(perf_counter() - started, 2)
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return 0
    except (FreehireError, CredentialError) as exc:
        print(json.dumps({"status": "blocked", "error_type": type(exc).__name__, "error": str(exc),
                          "seconds": round(perf_counter() - started, 2)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

