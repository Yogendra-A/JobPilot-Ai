"""Evaluate stored jobs locally or inspect an assessment."""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict

from backend.app.candidate_store import CandidateError, CandidateStore
from backend.app.config import PROJECT_ROOT
from backend.app.jobs_api import get_repository
from backend.app.matching.store import MatchStore


def cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("validate-profile", "evaluate-all", "stale", "stats", "recommendations", "ineligible", "review", "runs"):
        actions.add_parser(action)
    for action in ("requirements", "evaluate", "explain", "resume"):
        actions.add_parser(action).add_argument("job_id", type=int)
    return parser


def run(args, store: MatchStore) -> dict:
    action = args.action
    if action == "validate-profile":
        return store.candidate.validation()
    if action == "requirements":
        snapshot = store.snapshot(store.job(args.job_id), store._clock())
        return {"job_id": args.job_id, "requirements": [asdict(item) for item in snapshot.requirements]}
    if action == "evaluate":
        return store.run([args.job_id])
    if action in {"evaluate-all", "stale"}:
        # Current assessments are reused. A job with no assessment is also evaluated.
        return store.run()
    if action == "explain":
        return store.current(args.job_id)
    if action == "resume":
        result = store.current(args.job_id)
        return {"job_id": args.job_id, "stale": result["stale"], "selected": result["assessment"]["recommended_resume"],
                "variants": result["assessment"]["resume_assessments"]}
    if action == "stats":
        return store.stats()
    if action == "runs":
        return store.runs(50, 0)
    if action == "recommendations":
        return store.list(stale=False, disposition="PRIORITIZE", eligibility="ELIGIBLE",
                          vacancy_status="open", preference_suitability="ALIGNED")
    if action == "ineligible":
        return store.list(stale=False, eligibility="INELIGIBLE")
    return store.list(stale=False, manual_review=True)


def main() -> int:
    args = cli().parse_args()
    try:
        repository = get_repository()
        store = MatchStore(CandidateStore(repository.engine, PROJECT_ROOT / "data" / "resumes", PROJECT_ROOT / "cache" / "temp"))
        print(json.dumps(run(args, store), ensure_ascii=True, indent=2))
        return 0
    except CandidateError as exc:
        print(json.dumps({"error": exc.code}))
        return 2
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": "matching_input_unavailable", "type": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
