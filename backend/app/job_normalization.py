"""Normalize Freehire job data without filling in unknown values."""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

CITY_ALIASES = {
    "bengaluru": ("bengaluru", "bangalore", "bengalore"),
    "chennai": ("chennai", "madras"),
    "hyderabad": ("hyderabad", "secunderabad"),
    "mumbai": ("mumbai", "bombay"),
    "pune": ("pune", "poona"),
    "delhi": ("delhi", "new delhi"),
    "gurugram": ("gurugram", "gurgaon"),
    "noida": ("noida",),
    "kolkata": ("kolkata", "calcutta"),
    "kochi": ("kochi", "cochin"),
    "ahmedabad": ("ahmedabad",),
    "coimbatore": ("coimbatore",),
    "mysuru": ("mysuru", "mysore"),
    "thiruvananthapuram": ("thiruvananthapuram", "trivandrum"),
}
LOCATION_PATTERNS = {
    alias: re.compile(rf"(?<!\w){re.escape(alias)}(?!\w)")
    for aliases in CITY_ALIASES.values() for alias in aliases
}


def clean(value: object) -> str | None:
    if isinstance(value, str):
        return " ".join(value.split()) or None
    return None


def folded(value: object) -> str | None:
    value = clean(value)
    return unicodedata.normalize("NFKC", value).casefold() if value else None


def normalize_city(value: str) -> str:
    name = folded(value) or ""
    return next((city for city, aliases in CITY_ALIASES.items() if name in aliases), name)


def location_parts(value: object, extra_cities: list[str] | None = None) -> tuple[str | None, list[str] | None, str | None]:
    original = value.strip() if isinstance(value, str) and value.strip() else None
    normalized = folded(original)
    if not normalized:
        return original, None, None
    cities = set()
    for city, aliases in CITY_ALIASES.items():
        for alias in sorted(aliases, key=len, reverse=True):
            normalized, matches = LOCATION_PATTERNS[alias].subn(city, normalized)
            if matches:
                cities.add(city)
    for city in extra_cities or []:
        name = normalize_city(city)
        if name and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", normalized):
            cities.add(name)
    return original, sorted(cities) or None, normalized


def timestamp(value: object) -> str | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.utcoffset() is None:
        return None
    try:
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return None


def now_utc() -> str:
    return timestamp(datetime.now(timezone.utc))


def strings(value: object, transform=clean) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return list(dict.fromkeys(result for item in value if (result := transform(item)) is not None))


def token(value: object) -> str | None:
    value = folded(value)
    return re.sub(r"[ -]+", "_", value) if value else None


def country(value: object) -> str | None:
    value = folded(value)
    if value == "india":
        return "IN"
    return value.upper() if value and re.fullmatch("[a-z]{2}", value) else None


def currency(value: object) -> str | None:
    value = folded(value)
    return value.upper() if value and re.fullmatch("[a-z]{3}", value) else None


def amount(value: object) -> int | float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 2**53 and math.isfinite(value):
        return value
    return None


def web_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password:
            _ = parsed.port  # Reject malformed ports.
            return value
    except ValueError:
        pass
    return None


def canonical_application(value: str | None) -> str | None:
    if not value:
        return None
    parsed = urlsplit(value)
    host = parsed.hostname.removeprefix("www.")
    if host == "freehire.me" or host.endswith(".freehire.me"):
        return None
    if parsed.port and parsed.port not in (80, 443):
        host = f"{host}:{parsed.port}"
    path = parsed.path.rstrip("/")
    query = sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                   if not k.lower().startswith("utm_") and k.lower() not in {"gclid", "fbclid"})
    if not query and path.casefold() in {"", "/careers", "/jobs", "/apply", "/careers/jobs"}:
        return None
    return urlunsplit(("https", host, path, urlencode(query), ""))


def normalize_job(data: dict[str, Any], *, extra_cities: list[str] | None = None) -> dict[str, Any]:
    original, cities, location = location_parts(data.get("location"), extra_cities)
    company = clean(data.get("company"))
    title = clean(data.get("title"))
    description = data.get("description")
    description = description.strip() if isinstance(description, str) and description.strip() else None
    requirements = data.get("requirements")
    groups: dict[str, list[str]] = {"required": [], "preferred": []}
    if isinstance(requirements, list):
        for requirement in requirements:
            if isinstance(requirement, dict):
                priority = folded(requirement.get("priority"))
                text = clean(requirement.get("text"))
                if priority in groups and text and text not in groups[priority]:
                    groups[priority].append(text)
    application_url = web_url(data.get("apply_url"))
    period = token(data.get("salary_period"))
    period = {"annual": "year", "yearly": "year", "monthly": "month", "daily": "day", "hourly": "hour"}.get(period, period)
    work_mode = token(data.get("work_mode"))
    work_mode = {"on_site": "onsite", "on_premise": "onsite"}.get(work_mode, work_mode)
    salary_min, salary_max = (amount(data.get(key)) for key in ("salary_min", "salary_max"))
    flags = []
    if folded(company) in {"test", "test company", "test employer", "example company", "dummy company"}:
        flags.append("test_like_company_name")
    if folded(title) in {"test", "test job", "dummy job", "example job"}:
        flags.append("test_like_job_title")
    if salary_min is not None and salary_max is not None and salary_min > salary_max:
        flags.append("inverted_salary_range")
    content = folded(description)
    return {
        "company_name": company, "company_slug": clean(data.get("company_slug")),
        "title": title, "normalized_title": folded(title),
        "original_location": original, "countries": strings(data.get("countries"), country),
        "cities": cities, "normalized_location": location,
        "work_mode": work_mode if work_mode in {"remote", "onsite", "hybrid"} else None,
        "seniority": token(data.get("seniority")),
        "employment_type": token(data.get("employment_type")),
        "role_category": token(data.get("category")), "skills": strings(data.get("skills"), folded),
        "salary_min": salary_min, "salary_max": salary_max, "salary_currency": currency(data.get("salary_currency")),
        "salary_period": period if period in {"year", "month", "day", "hour"} else None,
        "summary": clean(data.get("summary")), "description": description,
        "mandatory_requirements": groups["required"] if isinstance(requirements, list) else None,
        "preferred_requirements": groups["preferred"] if isinstance(requirements, list) else None,
        "catalog_source": folded(data.get("source")), "freehire_url": web_url(data.get("url")),
        "application_url": application_url, "application_platform": folded(data.get("apply_via")),
        "application_requirements": strings(data.get("apply_requires")),
        "posted_at": timestamp(data.get("posted_at")), "first_seen_at": timestamp(data.get("first_seen_at")),
        "last_seen_at": timestamp(data.get("last_seen_at")), "closed_at": timestamp(data.get("closed_at")),
        "reality": folded(data.get("reality")),
        "fake_freshness": data.get("fake_freshness") if isinstance(data.get("fake_freshness"), bool) else None,
        "ghost_level": folded(data.get("ghost_level")), "ghost_criteria": strings(data.get("ghost_criteria"), folded),
        "review_flags": flags or None,
        "canonical_application_url": canonical_application(application_url),
        "content_fingerprint": hashlib.sha256(content.encode()).hexdigest() if content and len(content) >= 100 else None,
    }
