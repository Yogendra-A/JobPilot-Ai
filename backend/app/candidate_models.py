"""Typed input for the candidate's editable profile and resume metadata."""
from typing import Annotated, Literal
from datetime import date
import re

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, field_validator, model_validator

from .job_normalization import folded

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
def calendar_date(value: str) -> str:
    date.fromisoformat(value if len(value) == 10 else f"{value}-01")
    return value


def inverted(start: str | None, end: str | None) -> bool:
    if not start or not end:
        return False
    precision = min(len(start), len(end))
    return start[:precision] > end[:precision]


DateText = Annotated[
    str, StringConstraints(pattern=r"^\d{4}-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?$"),
    AfterValidator(calendar_date),
]
RoleText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9 +.#&/-]*$")]
ResumeType = Literal["AI_ML", "SOFTWARE_ENGINEERING", "GENERAL", "CUSTOM"]
Employment = Literal["full_time", "internship", "contract", "part_time"]
WorkMode = Literal["onsite", "hybrid", "remote"]
SkillCategory = Literal[
    "Programming", "Backend", "Frontend", "Databases", "Cloud", "DevOps", "Machine Learning",
    "Generative AI", "Computer Vision", "Audio AI", "Software Engineering", "Automation",
]
DEFAULT_ROLES = {
    "AI_ML": ["AI Engineer", "Machine Learning Engineer", "Generative AI Engineer", "Applied AI Engineer",
              "Data Scientist", "LLM Engineer", "RAG Engineer", "AI Agent Developer"],
    "SOFTWARE_ENGINEERING": ["Software Engineer", "Backend Engineer", "Python Developer", "Full-Stack Engineer", "Data Engineer"],
}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ResumeMetadata(Model):
    name: ShortText
    resume_type: ResumeType = "GENERAL"
    target_roles: list[RoleText] | None = Field(default=None, max_length=25)
    active: bool = True
    version_label: ShortText | None = None


class ResumePatch(Model):
    name: ShortText | None = None
    resume_type: ResumeType | None = None
    target_roles: list[RoleText] | None = Field(default=None, max_length=25)
    active: bool | None = None
    version_label: ShortText | None = None

    @model_validator(mode="after")
    def validate_nonnullable(self):
        if any(getattr(self, field) is None for field in {"name", "resume_type", "active", "target_roles"} & self.model_fields_set):
            raise ValueError("Only the version label can be cleared.")
        return self


class Personal(Model):
    name: ShortText | None = None
    email: ShortText | None = None
    phone: ShortText | None = None
    current_location: ShortText | None = None
    github_url: HttpUrl | None = None
    linkedin_url: HttpUrl | None = None
    portfolio_url: HttpUrl | None = None
    career_level: ShortText | None = None
    work_authorized_countries: list[Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]] | None = None
    experience_history_complete: bool | None = None

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        if value and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Invalid email format.")
        return value


class Education(Model):
    institution: ShortText
    degree: ShortText | None = None
    field_of_study: ShortText | None = None
    start_date: DateText | None = None
    graduation_date: DateText | None = None
    cgpa: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    cgpa_scale: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    percentage: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    graduation_status: ShortText | None = None

    @model_validator(mode="after")
    def validate_education(self):
        if self.cgpa is not None and self.cgpa_scale is not None and self.cgpa > self.cgpa_scale:
            raise ValueError("CGPA exceeds its scale.")
        if inverted(self.start_date, self.graduation_date):
            raise ValueError("Graduation precedes the start date.")
        return self


class Experience(Model):
    organization: ShortText
    role: ShortText | None = None
    employment_type: Employment | None = None
    start_date: DateText | None = None
    end_date: DateText | None = None
    responsibilities: list[LongText] = Field(default_factory=list, max_length=50)
    achievements: list[LongText] = Field(default_factory=list, max_length=50)
    technologies: list[ShortText] = Field(default_factory=list, max_length=100)
    evidence: LongText | None = None


class Skill(Model):
    original_name: ShortText
    normalized_name: ShortText | None = None
    category: SkillCategory | None = None
    evidence: LongText | None = None
    proficiency: ShortText | None = None
    verification: Literal["unverified", "confirmed"] = "unverified"


class Project(Model):
    name: ShortText
    description: LongText | None = None
    technologies: list[ShortText] = Field(default_factory=list, max_length=100)
    individual_contribution: LongText | None = None
    achievements: list[LongText] = Field(default_factory=list, max_length=50)
    github_url: HttpUrl | None = None
    demo_url: HttpUrl | None = None
    start_date: DateText | None = None
    end_date: DateText | None = None
    evidence: LongText | None = None


class Credential(Model):
    name: ShortText
    issuer: ShortText | None = None
    date: DateText | None = None
    credential_url: HttpUrl | None = None
    credential_id: ShortText | None = None
    project_name: ShortText | None = None
    track: ShortText | None = None
    participation_type: ShortText | None = None
    evidence: LongText | None = None


class Profile(Model):
    personal: Personal = Field(default_factory=Personal)
    education: list[Education] = Field(default_factory=list, max_length=100)
    experience: list[Experience] = Field(default_factory=list, max_length=100)
    skills: list[Skill] = Field(default_factory=list, max_length=200)
    projects: list[Project] = Field(default_factory=list, max_length=100)
    certifications: list[Credential] = Field(default_factory=list, max_length=100)
    hackathons: list[Credential] = Field(default_factory=list, max_length=100)
    achievements: list[LongText] = Field(default_factory=list, max_length=100)
    absent_skills: list[ShortText] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_records(self):
        for group in ("experience", "projects"):
            for record in getattr(self, group):
                if inverted(record.start_date, record.end_date):
                    raise ValueError(f"An entry in {group} has an inverted date range.")
        for group, keys in {
            "education": ("institution", "degree", "field_of_study"),
            "experience": ("organization", "role", "employment_type", "start_date"),
            "projects": ("name",),
            "certifications": ("name", "issuer", "date"),
            "hackathons": ("name", "issuer", "date"),
        }.items():
            entries = []
            for record in getattr(self, group):
                entries.append(tuple(
                    (record.start_date or "")[:7] if key == "start_date" else folded(getattr(record, key))
                    for key in keys
                ))
            if len(set(entries)) != len(entries):
                raise ValueError(f"Duplicate records in {group}.")
        return self


class Compensation(Model):
    amount: float = Field(ge=0, allow_inf_nan=False)
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    period: Literal["year", "month", "day", "hour"]


class Preferences(Model):
    target_roles: list[RoleText] | None = Field(default=None, min_length=1, max_length=25)
    preferred_locations: list[ShortText] | None = Field(default=None, min_length=1, max_length=25)
    work_modes: list[WorkMode] | None = Field(default=None, min_length=1, max_length=3)
    employment_types: list[Employment] | None = Field(default=None, min_length=1, max_length=4)
    max_preferred_experience_years: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    minimum_compensation: Compensation | None = None
    joining_availability: ShortText | None = None
    available_from: DateText | None = None
    paid_internships_only: bool | None = None
    relocation_preference: ShortText | None = None
    remote_work_eligibility: list[Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]] | None = Field(default=None, max_length=50)
    internship_min_months: int | None = Field(default=None, ge=0, le=60)
    internship_max_months: int | None = Field(default=None, ge=0, le=60)

    @model_validator(mode="after")
    def check_duration(self):
        if self.internship_min_months is not None and self.internship_max_months is not None and self.internship_min_months > self.internship_max_months:
            raise ValueError("Internship minimum exceeds its maximum.")
        return self
