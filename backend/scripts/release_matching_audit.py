"""Produce a private worksheet for independent review of real catalog assessments."""
from collections import Counter
import json

from backend.app.automation import Automation
from backend.app.config import PROJECT_ROOT
from backend.app.jobs_api import get_repository
from backend.app.matching.store import MatchStore


def main():
    repository = get_repository()
    matcher = MatchStore(Automation(repository).candidate)
    with repository.engine.connect() as db:
        jobs = [dict(row) for row in db.execute(matcher._jobs()).mappings()]
    assessments = {item["job_id"]:item for item in matcher._latest(jobs,detail=True)}
    results = []
    counts = Counter()
    for job in jobs:
        item = assessments.get(job["id"])
        decision = item["eligibility"] if item else "UNASSESSED"
        counts[decision] += 1
        evidence = item["assessment"] if item else {}
        conditions = [{key:row.get(key) for key in ("kind","snippet","outcome","priority","explanation","details","source")}
                      for row in evidence.get("requirements",[])]
        results.append({"job_id":job["id"],"title":job["title"],"company":job["company"],
                        "description":job["description"],"requirements":conditions,
                        "engine_decision":decision,"expected_decision":None,"disagreement_category":None,
                        "review_notes":None,"independent_review":False})
    directory = PROJECT_ROOT / "data/reports"
    directory.mkdir(parents=True,exist_ok=True)
    (directory/"release-matching-worksheet.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    print(dict(counts),"descriptions",sum(bool(row["description"]) for row in results),"independent labels",0)
    for row in results:
        for requirement in row["requirements"]:
            if requirement["kind"]=="other" and requirement["outcome"]=="UNKNOWN":
                print(row["job_id"],requirement["source"],ascii(requirement["snippet"])[:150])


if __name__ == "__main__":
    main()

