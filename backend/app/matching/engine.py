"""Deterministic evidence scoring and disposition."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime

from ..job_normalization import folded
from .domain import Requirement, Rules, SemanticComparison, SkillLexicon
from .eligibility import evaluate_requirement, skill_coverage, suitability, vacancy_quality
from .evidence import Evidence
from .requirements import extract_requirements


def role_classification(title: str, rules: Rules) -> list[str]:
    words = set(re.findall(r"\w+", title.casefold()))
    return [group for group, roles in rules.role_groups.items()
            if any(set(re.findall(r"\w+", role.casefold())).issubset(words) for role in roles)]


def _role_fit(title: str, roles: list[str], rules: Rules) -> float | None:
    if not roles:
        return None
    words = set(re.findall(r"\w+", title.casefold()))
    if any(set(re.findall(r"\w+", role.casefold())).issubset(words) for role in roles):
        return 100
    represented = {group for role in roles for group in role_classification(role, rules)}
    return 65 if represented.intersection(role_classification(title, rules)) else 0


@dataclass(frozen=True)
class Component:
    score: float | None
    status: str
    reason: str


def _fraction(fractions: list[float], label: str) -> Component:
    return (Component(sum(fractions) / len(fractions) * 100, "evaluated", label) if fractions else
            Component(None, "not_applicable", "No comparable job requirement."))


def calculate_score(components: dict[str, Component], weights: dict[str, float], *, sufficient: bool) -> dict:
    applicable = sum(weights[key] for key, component in components.items() if component.status != "not_applicable")
    breakdown = {}
    for key, component in components.items():
        contribution = (component.score or 0) * weights[key] / applicable if applicable and component.status != "not_applicable" else 0
        breakdown[key] = {**asdict(component), "score": round(component.score, 2) if component.score is not None else None,
                          "weight": weights[key], "contribution": round(contribution, 4)}
    value = round(sum(item["contribution"] for item in breakdown.values()), 2) if sufficient and applicable else None
    band = None
    if value is not None:
        band = "Excellent" if value >= 85 else "Strong" if value >= 70 else "Moderate" if value >= 55 else "Low"
    return {"score": value, "band": band, "incomplete": value is None,
            "applicable_weight": applicable, "components": breakdown}


def _score(
    job: dict, requirements: list[Requirement], outcomes: list[dict], candidate: Evidence, rules: Rules,
    lexicon: SkillLexicon, resume: dict | None = None, semantic: SemanticComparison | None = None,
) -> tuple[dict, list[dict], dict]:
    index = candidate.skill_index(lexicon, resume)
    mandatory = [req for req in requirements if req.kind == "skills" and req.priority == "mandatory" and not req.ambiguity]
    catalog = sorted({lexicon.canonical(label) for label in job.get("skills") or [] if isinstance(label, str)})
    preferred_skills = [req for req in requirements if req.kind == "skills" and req.priority == "preferred" and not req.ambiguity]
    wanted = {skill for req in mandatory + preferred_skills for group in req.value["all_of"] for skill in group}
    wanted.update(catalog)
    if not mandatory and catalog:
        mandatory = [Requirement("skills", {"all_of": [[item] for item in catalog]}, "", "", "catalog", "informational")]
    coverage = [skill_coverage(req, index) for req in mandatory]
    matched = sorted({item for cover in coverage for item in cover["matched"]})
    missing = [group for cover in coverage for group in cover["missing"]]
    aliases = []
    for req in mandatory + preferred_skills:
        for group in req.value["all_of"]:
            for name in group:
                label = req.value.get("labels", {}).get(name, name)
                if name.casefold() in index:
                    evidence = index[name.casefold()]
                    aliases.append({"canonical": name, "requirement_label": label,
                                    "match": "exact" if folded(label) == folded(name) and any(
                                        folded(item["label"]) == folded(name) for item in evidence) else "alias",
                                    "evidence": evidence})
    related = {
        name: [label for label in rules.related_skills.get(name, []) if label.casefold() in index]
        for name in sorted({item for group in missing for item in group})
    }
    evidence = {"matched": matched, "missing_groups": missing, "related": {key: value for key, value in related.items() if value},
                "confirmed_absent_groups": [group for outcome in outcomes if outcome["kind"] == "skills"
                                            for group in outcome["details"].get("rejected", [])], "matches": aliases,
                "coverage_basis": "requirements" if any(req.source != "catalog" for req in mandatory) else "catalog"}
    projects = []
    project_requirements = [req for req in requirements if req.kind == "project_evidence" and not req.ambiguity]
    wanted.update(skill for req in project_requirements for group in req.value["all_of"] for skill in group)
    for project in candidate.projects(lexicon, resume):
        overlap = sorted(set(project["skills"]) & wanted)
        if overlap:
            quality = len(overlap) / len(wanted)
            if semantic:
                quality = min(1.0, max(0.0, semantic.similarity(" ".join(project["skills"]), sorted(wanted))))
            projects.append({**project, "matched_topics": overlap, "relevance": round(quality * 100, 2)})
    projects.sort(key=lambda project: project["relevance"], reverse=True)

    exp = [row for row in outcomes if row["kind"] in {"experience", "fresher"}
           and row["priority"] == "mandatory" and row["outcome"] != "NOT_APPLICABLE"]
    if resume:
        experience_fractions = [float(row["outcome"] == "PASS" and resume["experience_present"]) for row in exp]
    else:
        experience_fractions = [float(row["outcome"] == "PASS") for row in exp]
    preferred = []
    for req, outcome in zip(requirements, outcomes, strict=True):
        if req.priority == "preferred" and outcome["outcome"] != "NOT_APPLICABLE":
            if req.kind == "skills" and not req.ambiguity:
                preferred.append(skill_coverage(req, index)["fraction"])
            elif not resume:
                preferred.append(float(outcome["outcome"] == "PASS"))
            elif req.kind in {"degree", "graduation_year", "cgpa_min", "discipline"}:
                preferred.append(float(outcome["outcome"] == "PASS" and "education" in resume["qualifications"]))
            else:
                preferred.append(0)
    role = _role_fit(job.get("title") or "", resume["target_roles"] if resume else candidate.preferences.get("target_roles") or [], rules)
    scores = {
        "skills": _fraction([item["fraction"] for item in coverage], "Share of recognized skill groups documented."),
        "projects": Component(projects[0]["relevance"] if projects else None,
                              "evaluated" if projects else "unavailable" if wanted else "not_applicable",
                              "Best documented project topic overlap." if projects else "No overlapping project evidence."),
        "experience": _fraction(experience_fractions, "Share of assessed work conditions supported."),
        "role": Component(role, "evaluated" if role is not None else "unavailable", "Role title or role family alignment."),
        "preferred": _fraction(preferred, "Share of preferred conditions supported by evidence."),
    }
    sufficient = bool(job.get("description") and (coverage or exp or projects or preferred_skills or project_requirements))
    return calculate_score(scores, rules.weights, sufficient=sufficient), projects, evidence


def assess(job: dict, candidate: Evidence, rules: Rules, lexicon: SkillLexicon, now: datetime,
           requirements: list[Requirement] | None = None) -> dict:
    requirements = extract_requirements(job, lexicon) if requirements is None else requirements
    index = candidate.skill_index(lexicon)
    evaluations = []
    for req in requirements:
        outcome, reason, details = evaluate_requirement(req, candidate, index, lexicon)
        evaluations.append({**asdict(req), "outcome": outcome, "explanation": reason, "details": details})
    mandatory = [form for form in evaluations if form["priority"] == "mandatory"]
    failures = [form["explanation"] for form in mandatory if form["outcome"] == "FAIL"]
    uncertain = [form["explanation"] for form in mandatory if form["outcome"] == "UNKNOWN"]
    if not job.get("description"):
        uncertain.append("A full job description is unavailable.")
    elif not any(form["outcome"] == "PASS" for form in mandatory) and not any(req.kind == "fresher" for req in requirements):
        uncertain.append("The posting did not establish enough assessable qualification evidence.")
    eligibility = "INELIGIBLE" if failures else "NEEDS_REVIEW" if uncertain else "ELIGIBLE"
    preferences = suitability(job, candidate, requirements, rules)
    quality = vacancy_quality(job, requirements, rules, now)
    scores, projects, skill_evidence = _score(job, requirements, evaluations, candidate, rules, lexicon)
    resumes = []
    for resume in candidate.resumes:
        if resume["parse_status"] not in {"parsed", "parsed_with_warnings"}:
            continue
        result, relevance, skills = _score(job, requirements, evaluations, candidate, rules, lexicon, resume)
        if result["score"] is None:
            continue
        field_for = {"degree": "education.degree", "cgpa_min": "education.cgpa",
                     "graduation_year": "education.graduation_date", "discipline": "education.field_of_study",
                     "student_status": "education.graduation_status", "percentage_min": "education.percentage",
                     "certification": "certifications.name"}
        missing_evidence = sorted({
            req.kind for req in requirements if req.priority == "mandatory" and req.kind in field_for
            and field_for[req.kind] not in resume.get("qualification_fields", [])
        })
        if not resume["experience_present"] and any(req.kind == "experience" and req.priority == "mandatory" for req in requirements):
            missing_evidence.append("experience")
        if not relevance and any(req.kind == "project_evidence" and req.priority == "mandatory" for req in requirements):
            missing_evidence.append("project_evidence")
        resumes.append({
            "id": resume["id"], "name": resume["name"], "version": resume["version"], "score": result["score"],
            "score_breakdown": result, "matched_skills": skills["matched"], "missing_skill_groups": skills["missing_groups"],
            "missing_evidence": missing_evidence,
            "projects": relevance, "experience_section_present": resume["experience_present"],
            "explanation": "Ranked by this resume's role associations, documented skill groups, project topics and experience section.",
        })
    resumes.sort(key=lambda resume: (-resume["score"], resume["id"]))
    if eligibility == "INELIGIBLE" or preferences["status"] == "MISMATCH" or quality["status"] in {"closed", "not_found"} or quality["deadline_passed"]:
        action = "SKIP"
    elif (eligibility == "NEEDS_REVIEW" or preferences["status"] == "UNKNOWN" or quality["verification_stale"]
          or quality["status"] != "open" or scores["incomplete"] or quality["ghost_level"]
          or quality["fake_freshness"] or quality["reality"] in {"stale", "likely-evergreen", "likely_evergreen"} or job.get("review_flags")):
        action = "REVIEW"
    else:
        action = "PRIORITIZE"
    selected = resumes[0] if resumes and action != "SKIP" else None
    return {"eligibility": eligibility, "disposition": action, "hard_failures": list(dict.fromkeys(failures)),
            "uncertain_requirements": list(dict.fromkeys(uncertain)), "requirements": evaluations,
            "preference_suitability": preferences, "vacancy": quality, "score": scores,
            "skill_evidence": skill_evidence, "relevant_projects": projects,
            "experience_alignment": [row for row in evaluations if row["kind"] == "experience"],
            "role_groups": role_classification(job.get("title") or "", rules),
            "resume_assessments": resumes, "recommended_resume": selected,
            "alternative_resume_score": resumes[1]["score"] if len(resumes) > 1 and selected else None,
            "application_url": job.get("application_url") or job.get("freehire_url")}
