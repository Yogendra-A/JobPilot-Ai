"""Fictional benchmark inputs, kept outside production matching."""
from datetime import datetime, timezone
from pathlib import Path
import json

from backend.app.matching.evidence import Evidence

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
CASES = json.loads((Path(__file__).parent / "fixtures" / "matching_cases.json").read_text(encoding="utf-8-sig"))


def fictional_candidate() -> Evidence:
    profile = {
        "personal": {"career_level": "Fresher", "current_location": "Bengaluru, India",
                     "work_authorized_countries": ["IN"]},
        "education": [{"degree": "B.Tech", "field_of_study": "Computer Science", "graduation_date": "2026-08",
                       "graduation_status": "graduated", "cgpa": 7.17, "cgpa_scale": 10}],
        "experience": [{"organization": "Fictional Systems", "employment_type": "internship",
                        "start_date": "2026-02", "end_date": "2026-05"}],
        "skills": [{"original_name": name, "verification": "confirmed"} for name in ["Python", "JS", "PyTorch", "SQL"]],
        "absent_skills": ["Azure"],
        "projects": [{"name": "Fictional inference demo", "description": "Python and PyTorch proof of concept."}],
    }
    provenance = {field: {"verification": "confirmed"} for field in (
        "personal.career_level", "personal.current_location", "personal.work_authorized_countries",
        "education", "experience", "skills", "projects", "absent_skills",
    )}
    preferences = {"target_roles": ["Python Developer", "AI Engineer"], "preferred_locations": ["Bengaluru", "Remote India"],
                   "employment_types": ["full_time", "internship"], "remote_work_eligibility": ["IN"],
                   "available_from": "2026-09-01"}
    return Evidence(profile, provenance, preferences)


def fictional_job(case: dict) -> dict:
    return {"id": 1, "title": "Junior Python Developer", "description": case["description"],
            "original_location": "Bengaluru", "work_mode": "onsite", "cities": ["bengaluru"],
            "employment_type": "full_time", "vacancy_status": "open", "vacancy_verified_at": NOW.isoformat(),
            **case.get("job", {})}
