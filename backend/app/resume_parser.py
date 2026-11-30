"""Local PDF worker. It reads bytes from stdin and writes only JSON to stdout."""
from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
import logging
import re
import sys
import unicodedata
from collections import defaultdict
from typing import Any

from .skills import normalized_skill, skill_aliases

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_TEXT = 200_000
MAX_STREAM_BYTES = 4 * 1024 * 1024
PDF_HEADER = re.compile(rb"%PDF-\d\.\d(?:\r|\n| )")
EMAIL = re.compile(r"(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])", re.I)
URL = re.compile(r"https?://[^\s<>]+", re.I)
LABELED = re.compile(r"^([\w /&-]{2,35}):\s*(.+)$")
HEADINGS = {
    "summary": "summary", "professional summary": "summary", "profile summary": "summary",
    "education": "education", "academic background": "education",
    "experience": "experience", "work experience": "experience", "professional experience": "experience",
    "internship": "internships", "internships": "internships", "internship experience": "internships",
    "projects": "projects", "personal projects": "projects", "academic projects": "projects",
    "skills": "technical_skills", "technical skills": "technical_skills", "technologies": "technical_skills",
    "certifications": "certifications", "certificates": "certifications",
    "hackathons": "hackathons", "achievements": "achievements", "awards": "achievements",
    "contact": "contact_information", "contact information": "contact_information",
}
LABELS = {
    "personal": {"name": "name", "email": "email", "phone": "phone", "mobile": "phone",
                 "location": "current_location", "github": "github_url", "linkedin": "linkedin_url",
                 "portfolio": "portfolio_url", "career level": "career_level"},
    "education": {"institution": "institution", "university": "institution", "degree": "degree",
                  "field of study": "field_of_study", "start date": "start_date", "graduation": "graduation_date",
                  "graduation date": "graduation_date", "status": "graduation_status", "cgpa": "cgpa"},
    "experience": {"organization": "organization", "company": "organization", "employer": "organization",
                   "role": "role", "position": "role", "employment type": "employment_type",
                   "start date": "start_date", "end date": "end_date", "responsibilities": "responsibilities",
                   "achievements": "achievements", "technologies": "technologies"},
    "projects": {"name": "name", "project": "name", "project name": "name", "description": "description",
                 "technologies": "technologies", "contribution": "individual_contribution", "achievements": "achievements",
                 "github": "github_url", "demo": "demo_url", "start date": "start_date", "end date": "end_date"},
    "certifications": {"name": "name", "issuer": "issuer", "date": "date", "credential url": "credential_url",
                       "credential id": "credential_id"},
    "hackathons": {"name": "name", "event": "name", "organizer": "issuer", "issuer": "issuer",
                   "date": "date", "track": "track", "project": "project_name", "participation": "participation_type",
                   "achievement": "participation_type"},
}
IDENTITY = {"education": "institution", "experience": "organization", "projects": "name",
            "certifications": "name", "hackathons": "name"}


def extract_pdf(data: bytes, *, validation_only: bool = False) -> dict[str, Any]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if not data or len(data) > MAX_BYTES or not PDF_HEADER.match(data):
        return {"error": "invalid_pdf"}
    try:
        with PdfReader(BytesIO(data), strict=True, xref_stream_maximum_entries=100_000) as doc:
            if doc.is_encrypted:
                return {"error": "encrypted_pdf"}
            page_count = len(doc.pages)
            if not 1 <= page_count <= MAX_PAGES:
                return {"error": "page_limit"}
            if validation_only:
                return {"page_count": page_count}
            pages = []
            warnings = []
            chars = 0
            for number, page in enumerate(doc.pages, start=1):
                content = page.get_contents()
                if content is not None and len(content.get_data()) > MAX_STREAM_BYTES:
                    return {"error": "page_content_limit"}
                raw = page.extract_text()
                chars += len(raw)
                if chars > MAX_TEXT:
                    return {"error": "text_limit"}
                pages.append(raw)
                if not raw.strip():
                    resources = page.get("/Resources")
                    objects = resources.get_object().get("/XObject") if resources is not None else None
                    image = objects is not None and any(
                        value.get_object().get("/Subtype") in {"/Image", "/Form"} for value in objects.get_object().values()
                    )
                    inline_image = content is not None and any(operation == b"INLINE IMAGE" for _, operation in content.operations)
                    warnings.append({"code": "image_only_page" if image or inline_image else "no_text_on_page", "page": number})
            if any("\ufffd" in page for page in pages):
                warnings.append({"code": "unrecognized_characters"})
            sections, evidence = analyze(pages)
            if all(not text.strip() for text in pages):
                status = "needs_ocr" if any(item["code"] == "image_only_page" for item in warnings) else "empty"
            else:
                status = "parsed_with_warnings" if warnings else "parsed"
            return {"page_count": page_count, "status": status, "warnings": warnings, "pages": pages,
                    "original_text": "\f".join(pages),
                    "normalized_text": "\f".join("\n".join(normalize_line(line) for line in page.splitlines()) for page in pages),
                    "sections": sections, "evidence": evidence}
    except (PdfReadError, ValueError, RuntimeError, OSError, TypeError, KeyError, AttributeError):
        return {"error": "invalid_pdf"}


def normalize_line(line: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", line).split())


def date_evidence(value: str) -> str:
    for format in ("%B %Y", "%b %Y", "%b. %Y"):
        try:
            return datetime.strptime(value, format).strftime("%Y-%m")
        except ValueError:
            continue
    return value


def analyze(pages: list[str]) -> tuple[list[dict], list[dict]]:
    aliases = skill_aliases()
    sections: list[dict] = []
    evidence: list[dict] = []
    lines: list[tuple[int, str]] = []
    section = "contact_information"

    def add(field: str, key: str, value: Any, page: int, snippet: str, section_name: str) -> None:
        if len(evidence) < 1000:
            evidence.append({"field": field, "entity_key": key, "value": value, "section": section_name,
                             "page": page, "snippet": snippet[:500], "method": "pdf_rules_v1", "verification": "unverified"})

    def flush() -> None:
        if not lines:
            return
        sections.append({"section": section, "first_page": lines[0][0], "last_page": lines[-1][0],
                         "text": "\n".join(line for _, line in lines)})
        if section == "technical_skills":
            for page, line in lines:
                values = line.split(":", 1)[-1]
                for label in re.split(r"[,;|\u2022]", values):
                    label = label.strip(" -\t")
                    if 1 <= len(label) <= 65 and len(label.split()) <= 7:
                        canonical = normalized_skill(label, aliases)
                        add("skills.name", canonical.casefold(), {"original_name": label, "normalized_name": canonical},
                            page, line, section)
        elif section == "contact_information":
            for page, line in lines:
                match = LABELED.match(line)
                if match and (name := LABELS["personal"].get(match[1].casefold())):
                    value = match[2].strip()
                    if name not in {"email", "github_url", "linkedin_url", "portfolio_url"} or (
                        name == "email" and EMAIL.fullmatch(value) or name.endswith("_url") and URL.fullmatch(value)
                    ):
                        add(f"personal.{name}", "", value, page, line, section)
                for email in EMAIL.findall(line):
                    add("personal.email", "", email, page, line, section)
                for raw in URL.findall(line):
                    url = raw.rstrip(".,);]")
                    if re.match(r"https?://(?:www\.)?github\.com/[^/]+/?$", url, re.I):
                        add("personal.github_url", "", url, page, line, section)
                    elif re.match(r"https?://(?:www\.)?linkedin\.com/in/", url, re.I):
                        add("personal.linkedin_url", "", url, page, line, section)
        elif section in {*IDENTITY, "internships"}:
            group = "experience" if section == "internships" else section
            identity = IDENTITY[group]
            entities: list[list[tuple[str, str, int, str]]] = [[]]
            for page, line in lines:
                match = LABELED.match(line)
                field = LABELS[group].get(match[1].casefold()) if match else None
                if field is None and group == "education" and re.search(r"\b(?:University|College|Institute)\b", line, re.I):
                    field = identity
                if field is None:
                    continue
                if field == identity and any(item[0] == identity for item in entities[-1]):
                    entities.append([])
                entities[-1].append((field, match[2].strip() if match else line, page, line))
            for entity in entities:
                label = next((item for item in entity if item[0] == identity), None)
                if not label:
                    continue
                key = " ".join(label[1].casefold().split())
                if group == "experience":
                    employment = next((item[1] for item in entity if item[0] == "employment_type"), None)
                    explicit = re.sub(r"[ -]+", "_", employment.casefold()) if employment else None
                    role = next((item[1] for item in entity if item[0] == "role"), "")
                    if not employment and (section == "internships" or re.search(r"\bintern(?:ship)?\b", role, re.I)):
                        explicit = "internship"
                        add("experience.employment_type", f"{key}|internship", "internship", label[2], label[3], section)
                    key = f"{key}|{explicit or 'unknown'}"
                for field, value, page, line in entity:
                    if field == "employment_type":
                        value = re.sub(r"[ -]+", "_", value.casefold())
                    if field == "date" or field.endswith("_date"):
                        value = date_evidence(value)
                    if field == "cgpa" and (score := re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:/\s*(\d+(?:\.\d+)?))?", value)):
                        add("education.cgpa", key, float(score[1]), page, line, section)
                        if score[2]:
                            add("education.cgpa_scale", key, float(score[2]), page, line, section)
                    else:
                        add(f"{group}.{field}", key, value, page, line, section)
        elif section == "achievements":
            for page, line in lines:
                add("achievements.text", line.casefold(), line, page, line, section)

    for page, text in enumerate(pages, start=1):
        for raw in text.splitlines():
            line = normalize_line(raw)
            if not line:
                continue
            label, separator, rest = line.partition(":")
            heading = HEADINGS.get(label.strip(" -").casefold()) if separator else HEADINGS.get(line.strip(" -").casefold())
            group = "experience" if section == "internships" else section
            if separator and rest.strip() and label.casefold() in LABELS.get(group, {}):
                heading = None
            if heading:
                flush()
                lines = []
                section = heading
                if rest.strip():
                    lines.append((page, rest.strip()))
            else:
                lines.append((page, line))
    flush()
    return sections, evidence


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    result = extract_pdf(sys.stdin.buffer.read(MAX_BYTES + 1), validation_only="--validate" in sys.argv)
    print(json.dumps(result, ensure_ascii=True))
