"""Initialize and operate the project-local JobPilot catalog."""
import argparse
import asyncio
import json

from pydantic import ValidationError

from backend.app.candidate_store import stored_search_preferences
from backend.app.config import get_settings
from backend.app.database import IngestionBusy, ingestion_lock
from backend.app.ingestion import configured_ingestion, execute_ingestion, search_plan, verify_vacancies
from backend.app.jobs_api import DATABASE_PATH, get_repository
from backend.app.mcp.freehire_search import SearchSession, make_client


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description=__doc__)
    actions = command.add_subparsers(dest="action", required=True)
    actions.add_parser("migrate")
    actions.add_parser("stats")
    recent = actions.add_parser("recent")
    recent.add_argument("--limit", type=int, choices=range(1, 101), default=10)
    verify = actions.add_parser("verify")
    verify.add_argument("--limit", type=int, choices=range(1, 501), default=50, metavar="1..500")
    ingest = actions.add_parser("ingest")
    ingest.add_argument("--role", dest="roles", action="append")
    ingest.add_argument("--city", dest="cities", action="append")
    ingest.add_argument("--days", dest="posted_within_days", type=int, choices=(3, 7, 14, 30))
    ingest.add_argument("--page-size", type=int)
    ingest.add_argument("--max-pages", type=int)
    ingest.add_argument("--detail-concurrency", type=int)
    ingest.add_argument("--detail-refresh-hours", type=int)
    ingest.add_argument("--remote-india", action=argparse.BooleanOptionalAction, default=None)
    return command


async def main() -> int:
    args = parser().parse_args()
    repository = get_repository()
    result = {"database": str(DATABASE_PATH)}
    exit_code = 0
    try:
        if args.action == "stats":
            result.update(repository.stats())
        elif args.action == "recent":
            result.update(repository.job_list(limit=args.limit, offset=0))
        elif args.action == "ingest":
            config = configured_ingestion(
                stored_search_preferences(repository.engine),
                **{key: value for key, value in vars(args).items() if key != "action" and value is not None},
            )
            search_plan(config)
            with ingestion_lock(DATABASE_PATH):
                session = SearchSession(make_client(get_settings()), config.detail_concurrency)
                run_id = repository.start_run(config.model_dump())
                run = await execute_ingestion(repository, session, config, run_id)
            result.update(run)
            exit_code = 0 if run["status"] == "completed" else 2
        elif args.action == "verify":
            with ingestion_lock(DATABASE_PATH):
                session = SearchSession(make_client(get_settings()))
                result.update(await verify_vacancies(repository, session, repository.vacancy_targets(args.limit)))
            exit_code = 2 if result["errors"] else 0
        else:
            result["status"] = "migrated"
    except (IngestionBusy, ValidationError, ValueError, OSError) as exc:
        result["error"] = str(exc) if isinstance(exc, IngestionBusy) else f"Invalid configuration or local I/O failure ({type(exc).__name__})."
        exit_code = 2
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
