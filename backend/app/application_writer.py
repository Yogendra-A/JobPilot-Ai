"""Evidence-constrained, offline application writing."""
from dataclasses import dataclass
import re
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .matching.domain import SkillLexicon
from .matching.evidence import Evidence

Material = Literal["email", "cover_letter", "linkedin_message", "referral", "introduction",
                   "interest", "fit", "technical", "project", "skills", "additional", "custom"]
Tone = Literal["natural", "concise", "formal", "technical", "linkedin"]


class DraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    job_id: int = Field(gt=0)
    resume_id: int = Field(gt=0)
    material: Material
    tone: Tone = "natural"
    question: str | None = Field(None, max_length=2000)
    character_limit: int | None = Field(None, ge=1, le=20000)
    word_limit: int | None = Field(None, ge=1, le=4000)

    @model_validator(mode="after")
    def require_question(self):
        if self.material == "custom" and not self.question:
            raise ValueError("A custom question is required.")
        return self


@dataclass(frozen=True)
class Fact:
    text: str
    field: str
    resume_ids: tuple[int, ...] = ()
    technologies: frozenset[str] = frozenset()

    def reference(self) -> dict:
        return {"claim": self.text, "field": self.field, "source": "confirmed_profile",
                "resume_evidence_ids": self.resume_ids}


class Writer(Protocol):
    name: str

    def write(self, request: DraftRequest, job: dict, facts: dict[str, list[Fact]]) -> tuple[str, list[Fact], list[str]]: ...


def tidy(value: str) -> str:
    return " ".join(value.split())


def sentence(value: str) -> str:
    return value if value.endswith((".", "?", "!")) else value + "."


def collect(evidence: Evidence, resume: dict, lexicon: SkillLexicon, topics: set[str]) -> dict[str, list[Fact]]:
    profile = evidence.profile
    groups: dict[str, list[Fact]] = {}
    selected_skills = evidence.skill_index(lexicon, resume)
    skills = []
    for index, row in enumerate(profile.get("skills", [])):
        if row.get("verification") != "confirmed":
            continue
        name = lexicon.canonical(row["original_name"])
        ids = tuple(item["evidence_id"] for item in selected_skills.get(name.casefold(), []))
        skills.append((name.casefold() in topics, bool(ids), Fact(
            sentence("My technical skills include " + tidy(row["original_name"])), f"skills.{index}.original_name", ids, frozenset({name.casefold()}))))
    skills.sort(key=lambda item: item[:2], reverse=True)
    groups["skills"] = [fact for _, _, fact in skills]
    groups["aligned_skills"] = [fact for aligned, _, fact in skills if aligned]

    projects = []
    if evidence.confirmed("projects"):
        for index, item in enumerate(profile.get("projects", [])):
            ids = tuple(row["evidence_id"] for row in resume["projects"]
                        if row.get("evidence_id") and (row.get("name") or "").casefold() == item["name"].casefold())
            description = item.get("individual_contribution")
            technologies = {lexicon.canonical(name).casefold() for name in item["technologies"]}
            body = sentence("My projects include " + tidy(item["name"]))
            if description:
                body += " " + sentence(tidy(description))
            elif item.get("description"):
                body += " " + sentence(tidy(item["description"]))
            projects.append((len(topics & technologies), bool(ids), Fact(body, f"projects.{index}", ids, frozenset(technologies))))
    projects.sort(key=lambda item: item[:2], reverse=True)
    groups["project"] = [fact for _, _, fact in projects]
    groups["aligned_project"] = [fact for score, on_resume, fact in projects if score or on_resume]

    experience = []
    if evidence.confirmed("experience"):
        for index, item in enumerate(profile.get("experience", [])):
            kind = item.get("employment_type")
            if kind not in {"internship", "full_time", "part_time", "contract"}:
                continue
            prefix = {"internship": "I interned at ", "full_time": "I worked full-time at ",
                      "part_time": "I worked part-time at ", "contract": "I did contract work for "}[kind]
            body = sentence(prefix + tidy(item["organization"]))
            technologies = {lexicon.canonical(name).casefold() for name in item["technologies"]}
            for detail in [*item["achievements"][:1], *item["responsibilities"][:1]][:1]:
                body += " " + sentence(tidy(detail))
            experience.append((len(topics & technologies), kind == "internship", Fact(body, f"experience.{index}", technologies=frozenset(technologies))))
    experience.sort(key=lambda item: item[:2], reverse=True)
    groups["experience"] = [fact for _, _, fact in experience]
    groups["internship"] = [fact for _, internship, fact in experience if internship]

    groups["education"] = []
    if evidence.confirmed("education"):
        for index, item in enumerate(profile.get("education", [])):
            if item.get("degree"):
                groups["education"].append(Fact(sentence(
                    f"My education includes {tidy(item['degree'])} at {tidy(item['institution'])}"), f"education.{index}"))
            if item.get("graduation_date"):
                groups.setdefault("graduation", []).append(Fact(
                    f"My recorded graduation date is {item['graduation_date']}.", f"education.{index}.graduation_date"))
            if item.get("percentage") is not None:
                groups.setdefault("percentage", []).append(Fact(
                    f"My academic percentage is {item['percentage']:g}%.", f"education.{index}.percentage"))
            if item.get("cgpa") is not None and item.get("cgpa_scale"):
                groups.setdefault("cgpa", []).append(Fact(
                    f"My CGPA is {item['cgpa']:g} out of {item['cgpa_scale']:g}.", f"education.{index}.cgpa"))
    personal = profile.get("personal", {})
    for key in ("portfolio_url", "github_url", "linkedin_url"):
        if evidence.confirmed("personal." + key) and personal.get(key):
            groups.setdefault("portfolio", []).append(Fact(personal[key], "personal." + key))
    locations = evidence.preferences.get("preferred_locations")
    if locations:
        groups["location"] = [Fact(sentence("My preferred locations are " + ", ".join(locations)), "preferences.preferred_locations")]
    return groups


def fits(text: str, request: DraftRequest) -> bool:
    return ((request.character_limit is None or len(text) <= request.character_limit)
            and (request.word_limit is None or len(text.split()) <= request.word_limit))


class TemplateWriter:
    name = "deterministic-local-v1"

    def write(self, request: DraftRequest, job: dict, facts: dict[str, list[Fact]]) -> tuple[str, list[Fact], list[str]]:
        material = request.material
        title = tidy(job["title"])
        company = tidy(job.get("company") or "")
        role = title + (f" at {company}" if company else "")
        greeting = "Dear Hiring Team," if request.tone == "formal" else "Hi Hiring Team,"
        inquiry = f"I’m applying for the {role} role."
        if request.tone == "formal":
            inquiry = f"I would like to be considered for the {role} position."
        if request.tone == "technical":
            inquiry = f"I’m applying for the {role} role and have highlighted relevant technical work below."
        short = request.tone in {"concise", "linkedin"}
        groups = ["aligned_skills", "aligned_project", "experience", "education"]
        openings = {
            "email": f"Subject: Application for {title}\n\n{greeting}\n\n{inquiry}",
            "cover_letter": f"{greeting}\n\n{inquiry}",
            "linkedin_message": f"Hi, I’m interested in the {role} role. Is it still accepting applications?",
            "referral": f"Hi, I’m interested in the {role} role. If you’re comfortable doing so, would you consider referring me?",
            "introduction": inquiry,
            "interest": "",
            "fit": "", "technical": "", "project": "", "skills": "", "additional": "", "custom": "",
        }
        sections = {
            "technical": ["aligned_skills", "aligned_project", "experience"],
            "project": ["aligned_project", "project"], "skills": ["aligned_skills", "skills"],
            "additional": ["portfolio", "education"], "interest": ["aligned_skills", "aligned_project"],
        }
        warnings = []
        if material == "custom":
            question = (request.question or "").casefold()
            if re.search(r"\b(salary|compensation|ctc|pay|notice period|availability|availab|join\w*|start date|authori[sz]\w*|right to work|work permits?|eligible to work|eligibility to work|visa|sponsor\w*|legal|citizen\w*|declar\w*|convict\w*|disabilit\w*|consent|agree|attest\w*|certify|relocat\w*|why|expectations)\b", question):
                return "", [], ["Candidate input required for this question."]
            topics = [
                (r"percent|marks", ["percentage"]), (r"cgpa|gpa", ["cgpa"]),
                (r"graduat", ["graduation"]), (r"degree|educat|university", ["education"]),
                (r"portfolio|github|linkedin|links", ["portfolio"]), (r"location|city", ["location"]),
                (r"internship|interned", ["internship"]),
                (r"project", ["aligned_project", "project"]),
                (r"technical experience|tech stack|technical skills", ["aligned_skills", "aligned_project"]),
            ]
            groups = next((keys for pattern, keys in topics if re.search(pattern, question)), [])
            technical = re.findall(r"\b(python|llms?|rag|machine learning|generative ai|ai/ml)\b", question)
            aliases = {"llm": "llms", "ai/ml": "machine learning"}
            requested = {aliases.get(term, term) for term in technical}
            if requested:
                scope = groups if groups in (["internship"], ["aligned_project", "project"]) else ["skills", "project", "experience"]
                specific = list(dict.fromkeys(fact for key in scope for fact in facts.get(key, [])
                                              if requested <= fact.technologies))
                groups = ["specific"]
                facts = {**facts, "specific": specific}
                if re.search(r"\b(years?|months?|how long|rate|proficiency)\b", question):
                    return "", [], ["Candidate input required for duration or proficiency claims."]
            if not groups:
                return "", [], ["Candidate input required. This question has no supported answer template."]
        else:
            groups = sections.get(material, groups)

        if material in {"email", "cover_letter", "fit", "introduction", "linkedin_message", "referral"}:
            primary = [facts[key][0] for key in groups if facts.get(key)]
        else:
            primary = []
        candidates = list(dict.fromkeys([*primary, *(fact for key in groups for fact in facts.get(key, []))]))
        if not candidates:
            if material in {"custom", "fit", "technical", "project", "skills", "additional", "interest"}:
                return "", [], warnings + ["Candidate input required. There is no relevant confirmed evidence to include."]
            warnings.append("There is no relevant confirmed qualification to include.")
        intro = openings[material]
        if not fits(intro, request):
            warnings.append("The opening exceeds the requested limit and was omitted.")
            intro = ""
        chosen: list[Fact] = []
        limit = 1 if short or material in {"project", "linkedin_message", "referral", "introduction"} else (
            4 if request.tone == "technical" or material in {"skills", "cover_letter"} else 3)
        for fact in candidates[:limit]:
            if fits("\n\n".join(filter(None, [intro, *[f.text for f in chosen], fact.text])), request):
                chosen.append(fact)
            else:
                warnings.append("A complete evidence statement was omitted to meet the length limit.")
        closing = "Thank you for your consideration." if request.tone == "formal" else "Thank you for your time."
        parts = [intro, *(fact.text for fact in chosen)]
        if material in {"email", "cover_letter"} and intro and fits("\n\n".join(filter(None, [*parts, closing])), request):
            parts.append(closing)
        result = "\n\n".join(filter(None, parts))
        if not result:
            warnings.append("No complete draft fits the available evidence and length limits.")
        return result, chosen, list(dict.fromkeys(warnings))
