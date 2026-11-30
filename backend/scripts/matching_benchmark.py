"""Report regression agreement on the fictional matching benchmark."""
from collections import Counter
import json

from backend.app.matching.domain import SkillLexicon, load_rules
from backend.app.matching.engine import assess
from backend.tests.matching_fixtures import CASES, NOW, fictional_candidate, fictional_job

STATES = ("ELIGIBLE", "INELIGIBLE", "NEEDS_REVIEW")


def main() -> None:
    rules = load_rules()
    lexicon = SkillLexicon(rules)
    candidate = fictional_candidate()
    matrix = Counter()
    failures = []
    disposition_failures = []
    for case in CASES:
        expected = case["expected"]
        actual = assess(fictional_job(case), candidate, rules, lexicon, NOW)
        outcome = actual["eligibility"]
        matrix[expected, outcome] += 1
        if expected != outcome:
            failures.append({"id": case["id"], "expected": expected, "actual": outcome, "reference_evidence": case["evidence"]})
        if case.get("disposition") and case["disposition"] != actual["disposition"]:
            disposition_failures.append(case["id"])
    print(json.dumps({
        "cases": len(CASES), "accuracy": round(sum(matrix[state, state] for state in STATES) / len(CASES), 4),
        "labels": STATES, "confusion_matrix_expected_rows": [[matrix[a, b] for b in STATES] for a in STATES],
        "false_eligible": sum(matrix[state, "ELIGIBLE"] for state in STATES if state != "ELIGIBLE"),
        "false_ineligible": sum(matrix[state, "INELIGIBLE"] for state in STATES if state != "INELIGIBLE"),
        "needs_review": sum(matrix[state, "NEEDS_REVIEW"] for state in STATES),
        "manual_review_matches": matrix["NEEDS_REVIEW", "NEEDS_REVIEW"],
        "failure_examples": failures, "disposition_failure_ids": disposition_failures,
    }, indent=2))


if __name__ == "__main__":
    main()
