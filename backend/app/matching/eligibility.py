"""Requirement-level decisions and independent preference and vacancy checks."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from ..job_normalization import folded, location_parts, normalize_city
from .domain import Outcome, Requirement, Rules, SkillLexicon
from .evidence import Evidence, candidate_country, date_bounds, experience_bounds
from .requirements import DEGREES


def skill_coverage(requirement: Requirement, known: dict, absent: set[str] | None = None) -> dict:
    groups = requirement.value["all_of"]
    absent = absent or set()
    matched = []
    missing = []
    rejected = []
    for group in groups:
        options = [name for name in group if name.casefold() in known]
        if options:
            matched.extend(options)
        else:
            missing.append(group)
            if all(name.casefold() in absent for name in group):
                rejected.append(group)
    return {"matched": sorted(set(matched)), "missing": missing, "rejected": rejected,
            "fraction": (len(groups) - len(missing)) / len(groups)}


def evaluate_requirement(
    req: Requirement, candidate: Evidence, skills: dict, lexicon: SkillLexicon,
) -> tuple[Outcome, str, dict]:
    empty = {}
    kind, value = req.kind, req.value
    if req.ambiguity:
        return "UNKNOWN", req.ambiguity, empty
    if kind in {"compensation", "employment_type", "deadline", "internship_duration", "internship_acceptance"}:
        return "NOT_APPLICABLE", "Recorded for suitability or timing.", empty
    if kind == "fresher" and not value["only"]:
        return "NOT_APPLICABLE", "The employer welcomes freshers.", empty
    if kind in {"cgpa_min", "graduation_year", "student_status", "degree", "discipline", "percentage_min"}:
        if not candidate.confirmed("education"):
            return "UNKNOWN", "Confirmed education evidence is unavailable.", empty
        rows = candidate.profile.get("education", [])
        if kind == "cgpa_min":
            numbers = [row["cgpa"] for row in rows if row.get("cgpa") is not None and row.get("cgpa_scale") == value["scale"]]
            return _any(numbers, lambda score: score >= value["minimum"],
                        "Confirmed CGPA meets the cutoff.", "Confirmed CGPA falls below the cutoff.",
                        "No confirmed CGPA is recorded on the required scale.",
                        details={"confirmed_values": numbers, "required": value})
        if kind == "percentage_min":
            numbers = [row["percentage"] for row in rows if row.get("percentage") is not None]
            return _any(numbers, lambda number: number >= value, "Confirmed percentage meets the cutoff.",
                        "Confirmed percentage falls below the cutoff.", "No confirmed academic percentage is recorded.")
        if kind == "graduation_year":
            numbers = [int(row["graduation_date"][:4]) for row in rows if row.get("graduation_date")]
            return _any(numbers, lambda year: year in value, "Recorded graduation year is accepted.",
                        "Recorded graduation year is outside the accepted years.", "No confirmed graduation year is recorded.",
                        details={"confirmed_years": numbers})
        if kind == "student_status":
            state = [folded(row.get("graduation_status")) for row in rows]
            if any(status in {"enrolled", "current student", "studying", "in progress", "pursuing"} for status in state):
                return "PASS", "Current enrollment is confirmed.", empty
            if state and all(status in {"graduated", "completed", "not enrolled"} for status in state):
                return "FAIL", "The posting requires enrollment, and the confirmed education status is completed.", empty
            return "UNKNOWN", "Graduation or enrollment status is unconfirmed.", empty
        if kind == "degree":
            terms = []
            for row in rows:
                degree = folded(row.get("degree")) or ""
                terms.extend(label for label, pattern in DEGREES.items() if re.search(r"(?<!\w)(?:" + pattern + r")(?!\w)", degree))
            accepts = lambda term: term in value or ("bachelor" in value and term in {"master", "doctorate"})
            if (not any(accepts(term) for term in terms)
                    and re.search(r"\b(?:currently pursuing|currently enrolled|in progress)\b", req.snippet, re.I)
                    and any(not row.get("graduation_status") for row in rows)):
                return "UNKNOWN", "The required degree is tied to current enrollment, which is unconfirmed.", empty
            return _any(terms, accepts,
                        "A confirmed degree satisfies the requirement.", "Confirmed degree level is outside the listed alternatives.",
                        "Degree level could not be established.")
        fields = [folded(row.get("field_of_study")) for row in rows if row.get("field_of_study")]
        return _any(fields, lambda field: any(term in field for term in value),
                    "Confirmed field of study matches.", "Confirmed academic discipline is outside the listed fields.",
                    "The field of study is unconfirmed.")
    if kind in {"experience", "fresher"}:
        value = value if kind == "experience" else {"min_months": 0, "max_months": 0, "scope": "professional"}
        types = {"full_time"} if value.get("scope") == "professional" else {"full_time", "contract", "part_time"}
        if value.get("internship_accepted"):
            types.add("internship")
        bounds = experience_bounds(candidate, types)
        low, high = bounds if bounds is not None else (None, None)
        minimum, maximum = value["min_months"], value["max_months"]
        detail = {"min_months": round(low, 2) if low is not None else None,
                  "max_months": round(high, 2) if high is not None else None, "counted_types": sorted(types)}
        if high is not None and high + 0.04 < minimum:
            if value.get("projects_accepted"):
                return "UNKNOWN", "Employer accepts equivalent projects. Work duration alone falls below the minimum.", detail
            return "FAIL", "Confirmed qualifying work duration falls below the minimum.", detail
        if maximum is not None and low is not None and low > maximum + 0.04:
            return "FAIL", "Confirmed qualifying work duration exceeds the stated maximum.", detail
        if (minimum == 0 or low is not None and low + 0.04 >= minimum) and (
            maximum is None or high is not None and high <= maximum + 0.04
        ):
            return "PASS", "Confirmed qualifying work meets the experience bounds.", detail
        return "UNKNOWN", "Available work evidence or month-level dates cannot resolve the experience bounds.", detail
    if kind == "skills":
        absent = {lexicon.canonical(item).casefold() for item in candidate.profile.get("absent_skills", [])} if candidate.confirmed("absent_skills") else set()
        inconsistent = absent.intersection(skills)
        relevant = {name.casefold() for group in value["all_of"] for name in group}
        if inconsistent & relevant:
            return "UNKNOWN", "Declared absence conflicts with recorded skill evidence.", empty
        detail = skill_coverage(req, skills, absent)
        if detail["rejected"]:
            return "FAIL", "The candidate explicitly confirmed absence of every skill in a mandatory group.", detail
        if detail["missing"]:
            return "UNKNOWN", "No evidence covers one or more required skill groups.", detail
        return "PASS", "Each required skill group has documented evidence.", detail
    if kind == "project_evidence":
        for project in candidate.projects(lexicon):
            index = {label.casefold(): True for label in project["skills"]}
            if (project["name"] and project["verification"] == "confirmed"
                    and not skill_coverage(req, index)["missing"]):
                return "PASS", "A documented project covers the required project topics.", empty
        return "UNKNOWN", "A project meeting the complete condition could not be confirmed.", empty
    if kind == "certification":
        names = [folded(record.get("name")) for record in candidate.profile.get("certifications", [])]
        if any(name and name in value.casefold() for name in names) and candidate.confirmed("certifications"):
            return "PASS", "A confirmed credential matches the posting.", empty
        return "UNKNOWN", "The required credential has no confirmed match.", empty
    if kind in {"remote_country", "location_requirement", "work_authorization"} and isinstance(value, list):
        if kind == "work_authorization":
            countries = candidate.profile.get("personal", {}).get("work_authorized_countries") if candidate.confirmed("personal.work_authorized_countries") else None
        elif kind == "remote_country":
            countries = candidate.preferences.get("remote_work_eligibility") or ([country] if (country := candidate_country(candidate)) else None)
        else:
            countries = [country] if (country := candidate_country(candidate)) else None
        if not countries:
            return "UNKNOWN", "Candidate country coverage or work authorization is unconfirmed.", empty
        if set(countries) & set(value):
            return "PASS", "Recorded country coverage satisfies the restriction.", empty
        return "FAIL", "Confirmed country coverage is outside the employer's restriction.", empty
    if kind == "location_requirement" and isinstance(value, dict):
        location = candidate.profile.get("personal", {}).get("current_location")
        cities = location_parts(location)[1] or []
        if candidate.confirmed("personal.current_location") and set(cities) & set(value["cities"]):
            return "PASS", "Confirmed location matches an explicitly named city.", empty
        return "UNKNOWN", "Employer location is explicit. Candidate access to that location needs review.", empty
    if kind == "relocation":
        preference = folded(candidate.preferences.get("relocation_preference"))
        if preference in {"yes", "open", "willing"}:
            return "PASS", "Candidate has indicated willingness to relocate.", empty
        return "UNKNOWN", "Relocation is required. Feasibility needs review.", empty
    if kind == "joining":
        available, required = date_bounds(candidate.preferences.get("available_from")), date_bounds(value)
        if available and required:
            if available[0] > required[1]:
                return "FAIL", "Confirmed availability is later than the required start.", empty
            if available[1] <= required[0]:
                return "PASS", "Confirmed availability meets the requested start.", empty
        return "UNKNOWN", "Availability evidence cannot resolve the start date.", empty
    if req.source == "catalog":
        return "NOT_APPLICABLE", "Catalog location is used for preference comparison.", empty
    return "UNKNOWN", "This condition requires manual review.", empty


def _any(values, predicate, positive: str, negative: str, unknown: str, *, details=None):
    outcome = "PASS" if any(predicate(value) for value in values) else "FAIL" if values else "UNKNOWN"
    return outcome, {"PASS": positive, "FAIL": negative, "UNKNOWN": unknown}[outcome], details or {}


def suitability(job: dict, candidate: Evidence, requirements: list[Requirement], rules: Rules) -> dict:
    prefs = candidate.preferences
    mismatches, unknowns, notes = [], [], []
    descriptions = {req.value for req in requirements if req.kind == "employment_type" and req.source != "catalog"}
    effective_type = next(iter(descriptions)) if len(descriptions) == 1 else job.get("employment_type")
    if len(descriptions) > 1:
        unknowns.append("Description lists conflicting employment types.")
    if descriptions and job.get("employment_type") and job["employment_type"] not in descriptions:
        notes.append("Catalog employment type differs from the description.")
    if prefs.get("employment_types"):
        if not effective_type:
            unknowns.append("Employment type is missing.")
        elif effective_type not in prefs["employment_types"]:
            mismatches.append("Employment type is outside candidate preferences.")
    work_mode = job.get("work_mode")
    locations = prefs.get("preferred_locations") or []
    remote_requirements = [req for req in requirements if req.kind == "remote_country"]
    if not work_mode and any(req.source != "catalog" for req in remote_requirements):
        work_mode = "remote"
    if prefs.get("work_modes"):
        if not work_mode:
            unknowns.append("Work mode is missing.")
        elif work_mode not in prefs["work_modes"]:
            mismatches.append("Work mode is outside candidate preferences.")
    if locations:
        if work_mode == "remote":
            if "remote india" not in {folded(location) for location in locations}:
                mismatches.append("India remote work is outside candidate location preferences.")
            coverage = [set(req.value) for req in remote_requirements if req.value]
            if coverage and any("IN" not in allowed for allowed in coverage):
                mismatches.append("Remote coverage excludes India.")
            elif not coverage:
                unknowns.append("Remote India coverage is unverified.")
        else:
            cities = job.get("cities") or location_parts(job.get("original_location"), locations)[1] or []
            if cities and not {normalize_city(city) for city in cities}.intersection(normalize_city(city) for city in locations):
                mismatches.append("City is outside candidate location preferences.")
            elif not cities:
                unknowns.append("Preferred city could not be verified.")
    paid = {req.value["paid"] for req in requirements if req.kind == "compensation" and "paid" in req.value}
    paid_only = prefs.get("paid_internships_only")
    if paid_only is None:
        paid_only = rules.paid_internships_only
    if effective_type == "internship" and paid_only:
        if paid == {False}:
            mismatches.append("The posting explicitly states the internship is unpaid.")
        elif paid != {True} and not (job.get("salary_min") or job.get("salary_max")):
            unknowns.append("Internship compensation is undisclosed.")
        elif len(paid) > 1:
            unknowns.append("Description gives conflicting internship compensation details.")
    preferred_exp = prefs.get("max_preferred_experience_years")
    if preferred_exp is not None and any(req.kind == "experience" and isinstance(req.value, dict)
                                         and req.value["min_months"] > preferred_exp * 12 for req in requirements
                                         if req.priority == "mandatory"):
        mismatches.append("Required experience exceeds the candidate's preferred ceiling.")
    minimum = prefs.get("minimum_compensation")
    if minimum:
        observed = [req.value for req in requirements if req.kind == "compensation" and req.source != "catalog"
                    and isinstance(req.value, dict) and req.value.get("salary_period") and req.value.get("salary_currency")]
        pay = observed[0] if len(observed) == 1 else job
        if (minimum["currency"], minimum["period"]) != (pay.get("salary_currency"), pay.get("salary_period")):
            unknowns.append("Comparable compensation is unavailable.")
        elif pay.get("salary_max") is not None and pay["salary_max"] < minimum["amount"]:
            mismatches.append("Advertised pay is below the candidate's minimum.")
        elif pay.get("salary_min") is None or pay["salary_min"] < minimum["amount"]:
            unknowns.append("The advertised range does not guarantee the candidate's minimum.")
    for req in requirements:
        if req.kind == "internship_duration" and (
            (prefs.get("internship_min_months") is not None and req.value < prefs["internship_min_months"])
            or (prefs.get("internship_max_months") is not None and req.value > prefs["internship_max_months"])
        ):
            mismatches.append("Internship duration is outside candidate preferences.")
    if any(req.kind == "relocation" for req in requirements) and folded(prefs.get("relocation_preference")) in {"no", "unwilling"}:
        mismatches.append("The posting requires relocation against the candidate's preference.")
    return {"status": "MISMATCH" if mismatches else "UNKNOWN" if unknowns else "ALIGNED",
            "mismatches": list(dict.fromkeys(mismatches)), "uncertain": list(dict.fromkeys(unknowns)), "notes": notes,
            "employment_type": effective_type, "work_mode": work_mode}


def vacancy_quality(job: dict, requirements: list[Requirement], rules: Rules, now: datetime) -> dict:
    state = job.get("vacancy_status") or "unknown"
    expired = any(req.kind == "deadline" and req.value and date.fromisoformat(req.value) < now.date() for req in requirements)
    if job.get("closed_at"):
        state = "closed"
    try:
        verified = datetime.fromisoformat(job.get("vacancy_verified_at") or "").astimezone(timezone.utc)
    except ValueError:
        verified = None
    stale = not verified or now - verified > timedelta(days=rules.vacancy_fresh_days)
    warnings = []
    if expired:
        warnings.append("The stated application deadline has passed.")
    if state != "open":
        warnings.append(f"Vacancy status is {state}.")
    if stale:
        warnings.append("Vacancy verification is missing or stale.")
    if job.get("fake_freshness"):
        warnings.append("Catalog reports a refreshed posting date.")
    if job.get("ghost_level"):
        warnings.append("Catalog reports possible vacancy-quality concerns.")
    if job.get("reality") in {"stale", "likely-evergreen", "likely_evergreen"}:
        warnings.append("The catalog describes this vacancy as stale or potentially evergreen.")
    if job.get("review_flags"):
        warnings.append("The catalog contains review flags.")
    return {"status": state, "verification_stale": stale, "deadline_passed": expired,
            "reality": job.get("reality"), "fake_freshness": job.get("fake_freshness"), "ghost_level": job.get("ghost_level"),
            "warnings": warnings}
