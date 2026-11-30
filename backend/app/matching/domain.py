from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..config import PROJECT_ROOT
from ..job_normalization import folded
from ..skills import normalized_skill, skill_aliases

ALGORITHM = "deterministic-4"
COMPONENTS = {"skills", "projects", "experience", "role", "preferred"}
Outcome = Literal["PASS", "FAIL", "UNKNOWN", "NOT_APPLICABLE"]


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1)
    weights: dict[str, float]
    vacancy_fresh_days: int = Field(ge=1, le=30)
    paid_internships_only: bool
    skill_terms: list[str]
    related_skills: dict[str, list[str]]
    role_groups: dict[str, list[str]]

    @model_validator(mode="after")
    def validate_weights(self):
        if (set(self.weights) != COMPONENTS or any(not math.isfinite(v) or v < 0 for v in self.weights.values())
                or not math.isclose(sum(self.weights.values()), 100, abs_tol=1e-8)):
            raise ValueError("Matching weights must specify all five components and sum to 100.")
        return self


@dataclass(frozen=True)
class Requirement:
    kind: str
    value: Any
    original: str
    snippet: str
    source: str
    priority: Literal["mandatory", "preferred", "informational"]
    confidence: Literal["high", "medium", "low"] = "high"
    ambiguity: str | None = None


class SemanticComparison(Protocol):
    """Optional future scorer for locally supplied project and job topic text."""

    def similarity(self, project_text: str, job_topics: list[str]) -> float: ...


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).translate(str.maketrans({"–": "-", "—": "-", "’": "'", "−": "-"}))


class SkillLexicon:
    def __init__(self, rules: Rules, extra: list[str] | None = None) -> None:
        self.aliases = skill_aliases()
        for term in [*rules.skill_terms, *(extra or [])]:
            term = term.strip()
            if 1 < len(term) <= 60 and re.fullmatch(r"[\w .+#/-]+", term):
                self.aliases.setdefault(folded(term), normalized_skill(term, self.aliases))
                if "-" in term:
                    self.aliases.setdefault(folded(term.replace("-", " ")), normalized_skill(term, self.aliases))
        alternatives = sorted(self.aliases, key=len, reverse=True)
        self.pattern = re.compile(r"(?<![\w+#])(?:" + "|".join(re.escape(s) for s in alternatives) + r")(?![\w+#])", re.I)

    def canonical(self, value: str) -> str:
        return normalized_skill(value, self.aliases)

    def find(self, value: str) -> list[tuple[str, str, int, int]]:
        text = normalize_text(value)
        return [(self.canonical(m.group()), m.group(), m.start(), m.end()) for m in self.pattern.finditer(text)]


def load_rules(path: Path | None = None) -> Rules:
    path = path or PROJECT_ROOT / "config" / "matching_rules.json"
    return Rules.model_validate_json(path.read_text(encoding="utf-8-sig"))
