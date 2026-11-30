"""Load local evidence without exporting contact details or raw resume snippets."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select

from ..candidate_store import CandidateError, CandidateStore
from ..job_normalization import CITY_ALIASES, folded
from ..schema_v2 import resumes
from .domain import SkillLexicon, digest


@dataclass
class Evidence:
    profile: dict
    provenance: dict
    preferences: dict
    resumes: list[dict] = field(default_factory=list)
    extracted: list[dict] = field(default_factory=list)
    conflict_count: int = 0

    def confirmed(self, field: str) -> bool:
        return self.provenance.get(field, {}).get("verification") == "confirmed"

    @property
    def version(self) -> str:
        return digest([self.profile, self.provenance, self.preferences])

    @property
    def resume_versions(self) -> dict[int, str]:
        return {r["id"]: digest(r) for r in self.resumes}

    def skill_index(self, lexicon: SkillLexicon, resume: dict | None = None) -> dict[str, list[dict]]:
        matches: dict[str, list[dict]] = {}
        if resume is None:
            for entry in self.profile.get("skills", []):
                label = entry.get("original_name")
                if label:
                    canonical = lexicon.canonical(entry.get("normalized_name") or label)
                    matches.setdefault(canonical.casefold(), []).append({
                        "label": label, "canonical": canonical, "source": "profile",
                        "verification": entry.get("verification", "unverified"),
                    })
        for version in [resume] if resume else self.resumes:
            for item in version["skills"]:
                matches.setdefault(item["canonical"].casefold(), []).append(item)
        return matches

    def projects(self, lexicon: SkillLexicon, resume: dict | None = None) -> list[dict]:
        candidates = []
        if resume is None:
            for project in self.profile.get("projects", []):
                if project.get("name"):
                    text = " ".join(str(project.get(key) or "") for key in
                                    ("name", "description", "technologies", "individual_contribution", "achievements"))
                    candidates.append({"name": project["name"], "skills": [skill[0] for skill in lexicon.find(text)],
                                       "source": "profile", "verification": "confirmed" if self.confirmed("projects") else "unverified"})
        for version in [resume] if resume else self.resumes:
            candidates.extend(version["projects"])
        return candidates

    def validation(self) -> dict:
        edu = self.profile.get("education", [])
        personal = self.profile.get("personal", {})
        experience = self.profile.get("experience", [])
        return {
            "profile_initialized": bool(self.provenance),
            "confirmed_fields": sorted(key for key in self.provenance if self.confirmed(key) and not key.startswith("personal.")),
            "graduation_status_present": any(item.get("graduation_status") for item in edu),
            "cgpa_present": any(item.get("cgpa") is not None and item.get("cgpa_scale") for item in edu),
            "academic_percentage_present": any(item.get("percentage") is not None for item in edu),
            "internship_records": sum(item.get("employment_type") == "internship" for item in experience),
            "full_time_records": sum(item.get("employment_type") == "full_time" for item in experience),
            "work_authorization_present": bool(personal.get("work_authorized_countries")),
            "counts": {key: len(self.profile.get(key, [])) for key in ("skills", "projects", "certifications", "hackathons")},
            "active_resumes": [{"id": r["id"], "type": r["resume_type"], "parse_status": r["parse_status"],
                                "warnings": len(r["parse_warnings"]), "skills": len(r["skills"]), "projects": len(r["projects"]),
                                "experience_present": r["experience_present"]} for r in self.resumes],
            "conflicts": self.conflict_count,
        }


def _projects(artifact: dict, resume_id: int, lexicon: SkillLexicon, explicit: list[dict]) -> list[dict]:
    projects = []
    for item in explicit:
        if item["field"] != "projects.name":
            continue
        related = [str(row["value"]) for row in explicit if row["entity_key"] == item["entity_key"] and row["section"] == "projects"]
        projects.append({"name": item["value"], "skills": [hit[0] for hit in lexicon.find(" ".join(related))],
                         "source": "resume", "resume_id": resume_id, "page": item["page"], "evidence_id": item["id"],
                         "verification": item["verification"]})
    if projects:
        return projects
    for section in artifact.get("sections", []):
        if section.get("section") != "projects":
            continue
        lines = [line.strip() for line in section["text"].splitlines() if line.strip()]
        headings = []
        for index, line in enumerate(lines[:-1]):
            next_lines = lines[index + 1:index + 3]
            if (line[0].isalnum() and 8 <= len(line) <= 95 and not line.endswith((".", ","))
                    and "http" not in line.casefold() and "@" not in line
                    and any(not following[0].isalnum() for following in next_lines)
                    and (not headings or index > headings[-1] + 1)):
                headings.append(index)
        if headings and headings[0] == 0:
            for start, end in zip(headings, headings[1:] + [len(lines)], strict=True):
                projects.append({
                    "name": lines[start], "skills": sorted({hit[0] for hit in lexicon.find(" ".join(lines[start:end]))}),
                    "source": "resume_project_heading", "resume_id": resume_id, "page": section["first_page"],
                    "verification": "unverified",
                })
        elif tokens := sorted({hit[0] for hit in lexicon.find(section["text"])}):
            projects.append({"name": None, "skills": tokens, "source": "resume_project_section",
                             "resume_id": resume_id, "page": section["first_page"], "verification": "unverified"})
    return projects


def load_evidence(store: CandidateStore, lexicon: SkillLexicon) -> Evidence:
    profile = store.profile()
    state = Evidence(profile["profile"], profile["field_provenance"], store.preferences()["preferences"],
                     conflict_count=len(store.conflicts()))
    with store.engine.connect() as connection:
        ids = list(connection.scalars(select(resumes.c.id).where(resumes.c.active).order_by(resumes.c.id)))
    for resume_id in ids:
        row = store.resume(resume_id)
        try:
            artifact = store.parsed(resume_id)
        except CandidateError as exc:
            if exc.status not in {404, 409}:
                raise
            artifact = {}
        items = artifact.get("evidence", [])
        skills = []
        for item in items:
            if item["field"] == "skills.name":
                label = item["value"]["original_name"]
                if not re.fullmatch(r"[\w .+#/-]{1,65}", label):
                    continue
                canonical = lexicon.canonical(item["value"]["normalized_name"])
                skills.append({"label": label, "canonical": canonical, "source": "resume", "resume_id": resume_id,
                               "verification": item["verification"], "evidence_id": item["id"], "page": item["page"]})
        sections = artifact.get("sections", [])
        state.resumes.append({
            **{key: row[key] for key in ("id", "name", "sha256", "target_roles", "resume_type", "parse_status", "parse_warnings",
                                         "version_label", "version", "updated_at")},
            "skills": skills, "projects": _projects(artifact, resume_id, lexicon, items),
            "experience_present": any(s["section"] in {"experience", "internships"} for s in sections),
            "qualifications": sorted({s["section"] for s in sections if s["section"] in {"certifications", "education", "hackathons"}}),
            "qualification_fields": sorted({item["field"] for item in items if item["section"] in {"education", "certifications"}}),
            "artifact_digest": digest(artifact.get("normalized_text")) if artifact else None,
        })
        state.extracted.extend({key: item[key] for key in ("id", "resume_id", "field", "entity_key", "value", "verification", "page")}
                               for item in items if not item["field"].startswith("personal."))
    return state


def candidate_country(evidence: Evidence) -> str | None:
    if not evidence.confirmed("personal.current_location"):
        return None
    value = folded(evidence.profile.get("personal", {}).get("current_location")) or ""
    india = ["india", *(alias for aliases in CITY_ALIASES.values() for alias in aliases)]
    if any(re.search(rf"(?<!\w){re.escape(city)}(?!\w)", value) for city in india):
        return "IN"
    if re.search(r"\b(?:usa|united states)\b", value):
        return "US"
    return None


def date_bounds(value: str | None) -> tuple[date, date] | None:
    if not value:
        return None
    try:
        if len(value) == 7:
            from calendar import monthrange

            first = date.fromisoformat(value + "-01")
            return first, first.replace(day=monthrange(first.year, first.month)[1])
        exact = date.fromisoformat(value)
        return exact, exact
    except ValueError:
        return None


def _covered_days(intervals: list[tuple[date, date]]) -> int:
    days = 0
    end = date.min.toordinal()
    for start, stop in sorted(intervals):
        first, last = start.toordinal(), stop.toordinal()
        days += max(0, last - max(first, end + 1) + 1)
        end = max(end, last)
    return days


def experience_bounds(evidence: Evidence, types: set[str]) -> tuple[float, float | None] | None:
    rows = evidence.profile.get("experience", []) if evidence.confirmed("experience") else []
    personal = evidence.profile.get("personal", {})
    confirmed_fresher = evidence.confirmed("personal.career_level") and folded(
        personal.get("career_level")) in {"fresher", "no professional experience"}
    declared_complete = (evidence.confirmed("personal.experience_history_complete")
                         and personal.get("experience_history_complete") is True and evidence.confirmed("experience"))
    lower, upper = [], []
    unknown = False
    for entry in rows:
        kind = entry.get("employment_type")
        if not kind:
            unknown = True
        if kind not in types:
            continue
        start, end = date_bounds(entry.get("start_date")), date_bounds(entry.get("end_date"))
        if not start or not end:
            unknown = True
            continue
        if end[0] >= start[1]:
            lower.append((start[1], end[0]))
        upper.append((start[0], end[1]))
    if not upper and not confirmed_fresher and not declared_complete:
        return None
    # 30.4375 is the mean calendar month length. Partial dates become an interval.
    return _covered_days(lower) / 30.4375, (
        _covered_days(upper) / 30.4375 if not unknown and (confirmed_fresher or declared_complete) else None
    )
