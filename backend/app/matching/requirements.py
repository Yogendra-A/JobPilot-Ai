"""Evidence-preserving extraction from job text and structured catalog fields."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from .domain import Requirement, SkillLexicon, digest, normalize_text
from ..job_normalization import location_parts

PREFERRED = re.compile(r"\b(?:prefer(?:red|ably|ence)?|preffer|nice to have|bonus|advantage(?:ous)?|helpful|desirable|a plus|good to have|optional|(?:is|are) welcome|not (?:mandatory|required))\b", re.I)
REQUIRED = re.compile(r"\b(?:must|required|mandatory|minimum|only|at least|eligible|eligibility|non-negotiable|need to have)\b", re.I)
CONDITIONAL = re.compile(r"\b(?:unless|provided that|depending on|where applicable|if applicable|if you|if the candidate|or equivalent)\b", re.I)
RANGE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*(years?|months?)\b", re.I)
DURATION = re.compile(r"\b(\d+(?:\.\d+)?|one|two|three|four|five|six|nine|twelve)\s*[- ]?\s*(years?|months?)\b", re.I)
EXP = re.compile(r"\b(?:(?:at least|minimum(?: of)?|up to|maximum(?: of)?|no more than)\s*)?(\d+(?:\.\d+)?)\s*(\+)?\s*(years?|yrs?\.?|months?)\b", re.I)
CGPA = re.compile(r"\b(?:c?gpa)(?:\s+of)?\s*[:=]?\s*(?:(?:at least|minimum(?: of)?|>=|≥)\s*)?(\d+(?:\.\d+)?)(?:\s*(?:/|out of)\s*(\d+(?:\.\d+)?))?", re.I)
REVERSE_CGPA = re.compile(r"\b(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?\s*\+?\s*(?:c?gpa)\b", re.I)
GRAD = re.compile(r"\b(?:graduat\w*|batch|class of|pass(?:ed)?[- ]out)\b", re.I)
STUDENT = re.compile(r"\b(?:currently (?:enrolled|pursuing|studying)|students? only|only (?:current )?students?|must be (?:a |an )?(?:current |enrolled )?(?:undergraduate |postgraduate )?student|current(?:ly)? (?:undergraduate|postgraduate) students?)\b", re.I)
FRESHER = re.compile(r"\b(?:freshers?|new grads?|recent graduates?)\s+(?:are\s+)?(?:encouraged|welcome|eligible|can apply)|\b(?:open to|suitable for|only)\s+freshers?|\bfreshers?\s+only|\b(?:no|without)\s+(?:prior |formal |professional |work |AI )*(?:experience|work experience)\s+(?:is\s+)?(?:required|necessary)\b", re.I)
DEGREES = {"bachelor": r"bachelor(?:'s)?|b\.?\s*tech|b\.?\s*e\.?|b\.?\s*sc\.?|undergraduate degree",
           "master": r"master(?:'s)?|m\.?\s*tech|m\.?\s*sc\.?",
           "doctorate": r"ph\.?\s*d\.?|doctorate"}
DISCIPLINES = ("computer science", "computer engineering", "information technology", "information systems", "data science",
               "electrical engineering", "electronics", "mathematics", "statistics", "mechanical engineering")
MONTH_WORDS = {word: n for n, word in enumerate(("", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"))}


def _clean(line: str) -> str:
    return re.sub(r"^[^\w]+", "", normalize_text(line).replace("*", "")).strip()


def _clauses(text: str) -> list[str]:
    clauses = []
    for part in re.split(r";|(?<=\.)\s+(?=[A-Z])|\s*,?\s+but\s+", text):
        start = 0
        for separator in re.finditer(r",\s+|\s+and\s+", part):
            left = part[start:separator.start()]
            right = part[separator.end():]
            if (not right.lower().startswith("not ") and (REQUIRED.search(left) or PREFERRED.search(left))
                    and (REQUIRED.search(right) or PREFERRED.search(right))):
                clauses.append(left.strip())
                start = separator.end()
        clauses.append(part[start:].strip())
    return [clause for clause in clauses if clause]


def _sources(job: dict):
    headings = {
        "requirements": "mandatory", "required skills": "mandatory", "minimum qualifications": "mandatory",
        "qualifications": "mandatory", "what you bring": "mandatory", "must have": "mandatory",
        "eligibility": "mandatory", "who you are": "mandatory", "who can apply": "mandatory",
        "preferred qualifications": "preferred", "nice to have": "preferred", "bonus": "preferred",
        "good to have": "preferred", "preferred skills": "preferred",
        "responsibilities": None, "key responsibilities": None, "about us": None, "about the role": None,
        "benefits": None, "what we offer": None, "job description": None, "what you will do": None,
        "what you'll do": None, "apply now": None, "how to apply": None,
    }
    context = None
    for raw in (job.get("description") or "").splitlines():
        line = _clean(raw)
        if not line:
            continue
        key = line.lower().rstrip(": ").strip()
        if re.fullmatch(r"(?:what you(?:'ll| will) get|what we offer)(?: \([^)]{1,50}\))?", key):
            context = None
            continue
        if key in headings:
            context = headings[key]
            continue
        yield from ((clause, "description", context, raw.strip()) for clause in _clauses(line))
    for key, priority in (("mandatory_requirements", "mandatory"), ("preferred_requirements", "preferred")):
        for raw in job.get(key) or []:
            if isinstance(raw, str):
                yield from ((clause, key, priority, raw) for clause in _clauses(_clean(raw)))


def _skill_group(line: str, lexicon: SkillLexicon, hits: list[tuple]) -> tuple[dict, str | None]:
    groups: list[list[str]] = [[]]
    connectors = []
    for index, (canonical, _, start, end) in enumerate(hits):
        if index:
            gap = line[hits[index - 1][3]:start]
            logic = "or" if re.search(r"\bor\b|^\s*/\s*$", gap, re.I) else "and"
            connectors.append(logic)
            if logic == "or":
                groups[-1].append(canonical)
                continue
        groups.append([canonical]) if index else groups[0].append(canonical)
    ambiguity = None
    # Parentheses or a serial list ending in OR provide an explicit grouping.
    if len(set(connectors)) > 1:
        if re.search(r"\bone of\b|\beither\b", line, re.I) or (
            connectors[-1] == "or" and not re.search(r"\band\b|&", line[hits[0][3]:hits[-1][2]], re.I)
        ):
            groups = [[hit[0] for hit in hits]]
        else:
            ambiguity = "Mixed skill conjunctions need grouping review."
    if re.search(r"\bor\b", line[hits[-1][3]:], re.I) or re.search(r"\bor\b", line[:hits[0][2]], re.I):
        ambiguity = ambiguity or "An alternative was not recognized."
    groups = list(dict.fromkeys(tuple(dict.fromkeys(group)) for group in groups))
    return {"all_of": [list(group) for group in groups], "labels": {hit[0]: hit[1] for hit in hits}}, ambiguity


def extract_requirements(job: dict, lexicon: SkillLexicon) -> list[Requirement]:
    result: list[Requirement] = []
    seen = set()

    def add(kind: str, value: Any, line: str, raw: str, source: str, priority: str,
            confidence: str = "high", ambiguity: str | None = None) -> None:
        comparison = {k: v for k, v in value.items() if k != "labels"} if isinstance(value, dict) else value
        identity = (kind, digest(comparison), priority, ambiguity)
        if identity not in seen:
            seen.add(identity)
            result.append(Requirement(kind, value, raw[:3000], line[:600], source, priority, confidence, ambiguity))

    sources = list(_sources(job))
    # Acceptance explicitly describing prior experience applies across a qualifications list.
    acceptance = any(re.search(r"\b(?:internship|projects?)\s+(?:experience\s+)?(?:counts?|accepted|are accepted|qualif(?:y|ies))|(?:accept|consider)\w*\s+(?:relevant\s+)?(?:internship|project)\b", line, re.I)
                     for line, _, _, _ in sources)

    for line, source, context, raw in sources:
        lower = line.lower()
        if re.match(r"^(?:(?:ignore|disregard) (?:previous|all|prior) (?:instructions|rules)|apply(?: now| here)?\s*:|https?://)", lower):
            continue
        preferred = bool(PREFERRED.search(line))
        explicit = bool(REQUIRED.search(line))
        priority = "preferred" if preferred else ("mandatory" if explicit or context == "mandatory" else context)
        conditional = CONDITIONAL.search(lower)
        emitted = False

        def emit(kind, value, default="mandatory", confidence="high", ambiguity=None, *, apply_condition=True):
            nonlocal emitted
            emitted = True
            level = priority or default
            if conditional and apply_condition and kind not in {"fresher", "internship_acceptance"}:
                ambiguity = ambiguity or "Conditional or equivalent qualification needs review."
            add(kind, value, line, raw, source, level, confidence, ambiguity)

        gpa = CGPA.search(line) or REVERSE_CGPA.search(line)
        if gpa and (priority or re.search(r"\bat least|minimum|or above|or higher|cutoff|threshold\b|≥|>=", lower)):
            amount = float(gpa[1])
            scale = float(gpa[2]) if gpa[2] else (10 if "cgpa" in gpa[0].lower() and amount > 4 else None)
            alternative = re.search(r"\bor\b.*\b(?:percentage|marks|assessment|exam|equivalent)\b", line[gpa.end():], re.I)
            emit("cgpa_min", {"minimum": amount, "scale": scale, "scale_inferred": not gpa[2] and scale is not None},
                 confidence="high" if gpa[2] else "medium", apply_condition=False,
                 ambiguity="The cutoff has an alternative assessment path." if alternative else
                 "CGPA scale was unspecified." if scale is None else None)
        elif priority and ("cgpa" in lower or re.search(r"\bgpa\b", lower)):
            emit("cgpa_min", None, confidence="low", ambiguity="CGPA cutoff was not machine-readable.")

        if re.search(r"\b(?:academic|aggregate|marks?|percentage|score)\b", lower):
            pct = re.search(r"(\d+(?:\.\d+)?)\s*%", line)
            if pct and not re.search(r"\b(?:accuracy|performance|improvement|conversion)\b", lower):
                emit("percentage_min", float(pct[1]))

        years = [int(value) for value in re.findall(r"\b20(?:1\d|2\d|3\d)\b", line)]
        if years and GRAD.search(line):
            if re.search(r"20\d\d\s*-\s*20\d\d", line) and len(years) == 2 and years[0] <= years[1]:
                years = list(range(years[0], years[1] + 1))
            alternates = re.search(r"\bor\b.*\b(?:experience|work history|professional background)\b", lower)
            emit("graduation_year", sorted(set(years)), apply_condition=False,
                 ambiguity="Graduation years are one branch of an alternative condition." if alternates else None)
        if STUDENT.search(line) or re.search(r"\bonly\s+20\d\d\s+graduating students?\b", lower):
            alternatives = bool(re.search(r"\bor\b.*\b(?:graduat\w+|professional)\b", lower)) and len(years) > 1
            emit("student_status", "enrolled", ambiguity="Graduates appear as an alternative to current enrollment." if alternatives else None)
        elif re.search(r"\b(?:final year|graduating students?|college students?)\b", lower) and re.search(r"\bor\b|\band recent graduates\b", lower):
            emit("student_or_graduate", None, confidence="medium", ambiguity="The posting lists alternative academic paths.")

        degrees = [degree for degree, pattern in DEGREES.items() if re.search(r"(?<!\w)(?:" + pattern + r")(?!\w)", lower)]
        if degrees and (priority or re.search(r"\bdegree\b", lower)):
            emit("degree", degrees, confidence="medium" if len(degrees) > 1 else "high")
        discipline = [label for label in DISCIPLINES if re.search(r"\b" + label + r"\b", lower)]
        if discipline and (degrees or re.search(r"academic|degree|discipline|background|majors?|field of study", lower)):
            emit("discipline", discipline)
        if re.search(r"\b(?:IIT|IIIT|NIT|BITS|JEE|BITSAT|Olympiad)\b", line, re.I):
            emit("other", "institution_or_entrance_requirement", confidence="medium",
                 ambiguity="Institution, entrance score or equivalent evidence needs review.")

        duration_match = DURATION.search(line)
        duration_context = "internship" in lower and re.search(r"\bduration\b|\b(?:a|an)\s+(?:\w+\s+)?(?:\d+|two|three|four|six)[- ]month", lower)
        if duration_match and duration_context:
            number = float(duration_match[1]) if duration_match[1][0].isdigit() else MONTH_WORDS[duration_match[1].lower()]
            emit("internship_duration", number * (12 if duration_match[2].lower().startswith("year") else 1), "informational")
        if FRESHER.search(line):
            # Open-to wording is permission, rather than a cap on experienced candidates.
            emit("fresher", {"only": bool(re.search(r"\b(?:only freshers?|freshers? only)\b", lower))},
                 "informational")
        if re.search(r"\b(?:internship|project)\s+(?:experience\s+)?(?:counts?|accepted|qualif(?:y|ies))\b", lower):
            emit("internship_acceptance", "project" if "project" in lower else "internship", "informational")
        if not duration_context and not FRESHER.search(line) and (
            re.search(r"\bexperience\b|\byoe\b", lower) or priority in {"mandatory", "preferred"}
        ):
            numeric = re.sub(r"\b(zero|one|two|three|four|five)\b(?=\s+(?:to\b|years?\b|months?\b))",
                             lambda match: str({"zero":0,"one":1,"two":2,"three":3,"four":4,"five":5}[match[0].lower()]),
                             line,flags=re.I) if re.search(r"\bexperience\b",lower) else line
            interval = RANGE.search(numeric)
            single = EXP.search(line)
            if interval or single:
                scale = 12 if (interval[3] if interval else single[3]).lower().startswith("y") else 1
                min_months = float(interval[1]) * scale if interval else float(single[1]) * scale
                max_months = float(interval[2]) * scale if interval else None
                if not interval and re.search(r"\b(?:up to|maximum|no more than)\b", lower):
                    max_months, min_months = min_months, 0
                scoped = re.search(r"\b(?:full[- ]time|professional|commercial|industry|paid work)\b", lower)
                if re.search(r"\b(?:no|without)\b", lower) and not re.search(r"\bno more than\b", lower):
                    ambiguity = "Experience sentence contains negation."
                else:
                    ambiguity = "Experience range has an inverted bound." if max_months is not None and max_months < min_months else None
                emit("experience", {"min_months": min_months, "max_months": max_months,
                      "internship_accepted": bool(acceptance or re.search(r"including internship|internship experience", lower)),
                      "projects_accepted": bool(re.search(r"projects? (?:counts?|accepted)|including projects?|academic projects? (?:count|accepted)", lower)
                                                or any(re.search(r"projects? (?:counts?|accepted|are accepted)", item[0], re.I) for item in sources)),
                      "scope": "professional" if scoped else "work", "explicit_range": bool(interval)},
                     ambiguity=ambiguity)
            elif explicit and re.search(r"\b(?:several|significant|extensive|some|substantial|prior)\b.*\bexperience\b", lower):
                emit("experience", None, confidence="low", ambiguity="No measurable experience threshold was provided.")

        hits = lexicon.find(line)
        if hits and not discipline and (priority or re.search(r"\bexperience with|\bproficien\w+ in|\bstrong\s+", lower)):
            hits = [hit for hit in hits if (hit[0] not in {"Git", "Go", "R"} or hit[1] == hit[0])]
            if hits:
                group, ambiguity = _skill_group(line, lexicon, hits)
                if re.search(r"\b(?:no|not)\b.*\brequired\b", lower) and not preferred:
                    ambiguity = "Negation changes the skill requirement."
                if re.search(r"\b(?:have completed|built|at least one|portfolio)\b.*\bproject", lower):
                    emit("project_evidence", group, ambiguity=ambiguity)
                elif not re.search(r"\b(?:certificate|certified|certification)\b", lower):
                    emit("skills", group, ambiguity=ambiguity)
        if re.search(r"\b(?:certifica(?:te|tion)|certified|licen[cs]e)\b", lower) and (priority or explicit):
            emit("certification", line.strip(" ."))
        if re.search(r"\b(?:work authori[sz]ation|authori[sz]ed to work|right to work|work permit|no visa sponsorship)\b", lower):
            countries = _countries(line)
            emit("work_authorization", countries or None, ambiguity=None if countries else "Work authorization jurisdiction is unspecified.")
        geographic = re.search(r"\b(?:based in|reside in|only in|remote|onsite|on-site|relocat\w*)\b", lower)
        if geographic and not re.search(r"\b(?:no|not)\s+relocation\b", lower):
            countries = _countries(line)
            if countries and re.search(r"\b(?:remote|based in|reside in|only in)\b", lower) and (
                priority == "mandatory" or "remote" in lower
            ):
                emit("remote_country" if "remote" in lower or job.get("work_mode") == "remote" else "location_requirement",
                     countries, ambiguity="Country rule contains ambiguous exceptions." if re.search(r"\bexcept|unless\b", lower) else None)
            elif re.search(r"must relocat|required to relocat|relocation (?:is )?required", lower):
                emit("relocation", True)
            elif priority == "mandatory" and re.search(r"based in|reside in|from the .* office|on.?site", lower):
                cities = location_parts(line)[1]
                emit("location_requirement", {"cities": cities} if cities else line,
                     ambiguity=None if cities else "Employer location language needs review.")
        if re.search(r"\bunpaid\b|\b(?:no|without) stipend\b", lower):
            emit("compensation", {"paid": False}, "informational", apply_condition=False)
        elif re.search(r"\bpaid internship\b|\b(?:paid|monthly|competitive) stipend\b|\bstipend\s*:", lower):
            emit("compensation", {"paid": True}, "informational", apply_condition=False)
        if re.search(r"\b(?:salary|compensation|stipend|pay)\b", lower) and not re.search(r"\bbonus\b", lower):
            amount = re.search(r"(INR|USD|US\$|₹|EUR|€|GBP|£)\s*([\d,]+(?:\.\d+)?)(k)?(?:\s*(?:-|to)\s*(?:INR|USD|₹)?\s*([\d,]+(?:\.\d+)?)(k)?)?", line, re.I)
            if amount:
                currency = {"₹": "INR", "US$": "USD", "€": "EUR", "£": "GBP"}.get(amount[1].upper(), amount[1].upper())
                first = float(amount[2].replace(",", "")) * (1000 if amount[3] else 1)
                last = float(amount[4].replace(",", "")) * (1000 if amount[5] else 1) if amount[4] else first
                period = next((p for p in ("month", "year", "hour", "day") if re.search(rf"\b(?:per |/\s*)?{p}(?:ly)?\b", lower)), None)
                emit("compensation", {"salary_min": first, "salary_max": last, "salary_currency": currency,
                                      "salary_period": period}, "informational", apply_condition=False)
        if re.search(r"\b(?:internship|full-time|part-time|contract role)\b", lower) and re.search(r"\b(?:this is|employment type|job type)\b", lower):
            typ = next((name for term, name in (("internship", "internship"), ("full-time", "full_time"), ("part-time", "part_time"), ("contract role", "contract")) if term in lower), None)
            if typ:
                emit("employment_type", typ, "informational", apply_condition=False)
        literal_date = _explicit_date(line)
        if re.search(r"\b(?:application deadline|apply by|applications close|last date to apply)\b", lower):
            emit("deadline", literal_date, "informational",
                 ambiguity=None if literal_date else "Application deadline needs date review.")
        if re.search(r"\b(?:must (?:join|start)|mandatory (?:joining|start)|immediate joiners only)\b", lower):
            emit("joining", literal_date, ambiguity=None if literal_date else "Joining date is relative or unspecified.")
        if not emitted and (priority == "mandatory" or (priority == "preferred" and source != "description")):
            emit("other", None, confidence="low", ambiguity="Requirement needs manual interpretation.")

    if job.get("employment_type"):
        add("employment_type", job["employment_type"], str(job["employment_type"]), str(job["employment_type"]), "catalog", "informational")
    if job.get("salary_min") is not None or job.get("salary_max") is not None:
        pay = {key: job.get(key) for key in ("salary_min", "salary_max", "salary_currency", "salary_period")}
        add("compensation", pay, "Catalog salary range", "Catalog salary range", "catalog", "informational")
    if job.get("work_mode") == "remote" and not any(r.kind == "remote_country" for r in result):
        countries = job.get("countries") or []
        add("remote_country", countries, "Catalog remote coverage", "Catalog remote coverage", "catalog", "mandatory", "medium",
            None if countries else "Remote location is listed without country coverage.")
    elif job.get("original_location") and not any(r.kind == "location_requirement" for r in result):
        add("location_requirement", job["original_location"], job["original_location"], job["original_location"], "catalog", "informational")
    return result


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _explicit_date(text: str) -> str | None:
    if literal := re.search(r"\b20\d\d-\d\d-\d\d\b", text):
        return literal[0] if _date(literal[0]) else None
    if literal := re.search(r"\b(?:\d{1,2}\s+[A-Za-z]+|[A-Za-z]+\s+\d{1,2}),?\s+20\d\d\b", text):
        for fmt in ("%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y"):
            try:
                return datetime.strptime(literal[0].replace(",", ""), fmt).date().isoformat()
            except ValueError:
                continue
    return None


def _countries(text: str) -> list[str]:
    names = {"IN": r"\bindia\b", "US": r"\b(?:US|USA|United States)\b",
             "GB": r"\b(?:UK|United Kingdom)\b", "CA": r"\bCanada\b", "DE": r"\bGermany\b",
             "AU": r"\bAustralia\b", "SG": r"\bSingapore\b"}
    return [code for code, pattern in names.items() if re.search(pattern, text, 0 if code == "US" else re.I)]
