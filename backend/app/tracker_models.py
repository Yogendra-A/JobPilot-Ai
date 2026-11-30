"""Typed input for the personal recruitment pipeline."""
from datetime import date, datetime, timezone
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Status = Literal["SHORTLISTED", "PREPARING", "APPLIED", "APPLICATION_ACKNOWLEDGED", "ASSESSMENT",
                 "INTERVIEW", "OFFER", "ACCEPTED", "REJECTED", "WITHDRAWN", "ON_HOLD", "NO_RESPONSE"]
Priority = Literal["low", "normal", "high"]
Name = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Notes = Annotated[str, StringConstraints(max_length=20000)]
OPENING = {"SHORTLISTED", "PREPARING"}
OPTIONAL_SUBMISSION = {"ON_HOLD", "WITHDRAWN"}
EMPLOYER = {"APPLICATION_ACKNOWLEDGED", "ASSESSMENT", "INTERVIEW", "OFFER", "ACCEPTED", "REJECTED"}
TERMINAL = {"ACCEPTED", "REJECTED", "WITHDRAWN"}
TRACKER_ZONE = "Asia/Kolkata"


def url(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username is not None
            or re.search(r"[\s\x00-\x1f\\]", value)):
        raise ValueError("Use an HTTP or HTTPS URL without credentials.")
    _ = parsed.port
    return value


def zone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Use a valid IANA time zone.") from None
    return value


def day(value: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Use YYYY-MM-DD.")
    return date.fromisoformat(value).isoformat()


def deadline(value: str) -> str:
    if len(value) == 10:
        return day(value)
    parsed = datetime.fromisoformat(value)
    if not parsed.tzinfo or "T" not in value:
        raise ValueError("A timestamp must include its UTC offset.")
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


Day = Annotated[str, AfterValidator(day)]
Deadline = Annotated[str, AfterValidator(deadline)]
Link = Annotated[str, StringConstraints(max_length=2048), AfterValidator(url)]
Zone = Annotated[str, StringConstraints(max_length=100), AfterValidator(zone)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ApplicationFields(Input):
    company: Name | None = None
    title: Name | None = None
    source: Name | None = None
    location: Name | None = None
    work_mode: Name | None = None
    employment_type: Name | None = None
    role_category: Name | None = None
    application_url: Link | None = None
    description: Notes | None = None
    notes: Notes | None = None
    compensation: Name | None = None
    application_deadline: Deadline | None = None
    next_action: Name | None = None
    next_action_deadline: Deadline | None = None
    priority: Priority = "normal"


class Create(ApplicationFields):
    job_id: int | None = Field(None, gt=0)
    resume_id: int | None = Field(None, gt=0)
    status: Status = "SHORTLISTED"
    application_date: Day | None = None
    confirm_submission: bool = False
    allow_duplicate: bool = False


class Edit(ApplicationFields):
    revision: int = Field(gt=0)
    archived: bool | None = None
    resume_id: int | None = Field(None, gt=0)
    allow_duplicate: bool = False


class Transition(Input):
    revision: int = Field(gt=0)
    status: Status
    occurred_on: Day | None = None
    application_date: Day | None = None
    confirm_submission: bool = False
    correction: bool = False
    clear_submission: bool = False
    notes: Notes | None = None

    @model_validator(mode="after")
    def verify_correction(self):
        if self.correction and not self.notes:
            raise ValueError("A correction requires a note.")
        if self.clear_submission and (not self.correction or self.application_date):
            raise ValueError("Clearing a submission requires a correction without a replacement date.")
        return self


class Stage(Input):
    kind: Literal["online_assessment","coding_test","take_home","ai_interview","technical_interview",
                  "system_design","hr_interview","hiring_manager","final_interview","other"]
    name: Name
    start: Deadline | None = None
    deadline: Deadline | None = None
    timezone: Zone | None = None
    duration_minutes: int | None = Field(None, ge=1, le=1440)
    location: Name | None = None
    meeting_url: Link | None = None
    instructions: Notes | None = None
    preparation: Notes | None = None
    status: Literal["pending", "scheduled", "completed", "canceled"] = "pending"
    completed_at: Deadline | None = None
    outcome: Name | None = None
    follow_up: Notes | None = None

    @model_validator(mode="after")
    def check_timing(self):
        if self.start and len(self.start) == 10:
            raise ValueError("A scheduled start needs an offset-aware timestamp.")
        if self.completed_at and (len(self.completed_at) == 10 or self.status != "completed"):
            raise ValueError("A completion timestamp requires completed status and a time with UTC offset.")
        if self.start and self.deadline and len(self.deadline) > 10 and self.start > self.deadline:
            raise ValueError("Deadline precedes the scheduled start.")
        return self


class FollowUp(Input):
    purpose: Name
    due: Deadline
    priority: Priority = "normal"
    notes: Notes | None = None
    completed_on: Day | None = None
    status: Literal["pending", "completed", "canceled"] = "pending"

    @model_validator(mode="after")
    def check_completion(self):
        if self.completed_on and self.status != "completed":
            raise ValueError("A completion date requires completed status.")
        return self


class Contact(Input):
    name: Name
    company: Name | None = None
    role: Name | None = None
    email: Name | None = None
    linkedin_url: Link | None = None
    source: Name | None = None
    last_contact: Day | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def check_email(self):
        if self.email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", self.email):
            raise ValueError("Enter a valid email address.")
        return self


class Material(Input):
    draft_id: int = Field(gt=0)
    version: int = Field(gt=0)


class Note(Input):
    notes: Annotated[str, StringConstraints(min_length=1, max_length=20000)]


class TrackerSettings(Input):
    timezone: Zone


class CSVInput(Input):
    csv: Annotated[str, StringConstraints(min_length=1, max_length=750000)]


class CSVConfirm(CSVInput):
    preview_id: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    confirm: Literal[True]
    confirm_submissions: bool = False
