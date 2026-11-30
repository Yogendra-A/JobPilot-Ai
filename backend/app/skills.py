"""Deterministic skill alias matching. Unlisted technologies keep their own labels."""
import json

from .config import PROJECT_ROOT
from .job_normalization import folded


def skill_aliases() -> dict[str, str]:
    path = PROJECT_ROOT / "config" / "skill_aliases.json"
    mapping = {}
    for canonical, aliases in json.loads(path.read_text(encoding="utf-8-sig")).items():
        for label in [canonical, *aliases]:
            key = folded(label)
            if not key or (key in mapping and mapping[key] != canonical):
                raise ValueError("Skill alias configuration has an empty or ambiguous alias.")
            mapping[key] = canonical
    return mapping


def normalized_skill(name: str, aliases: dict[str, str]) -> str:
    return aliases.get(folded(name), " ".join(name.split()))
