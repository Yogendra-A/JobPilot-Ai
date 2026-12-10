"""Independent manual discovery. Provider payloads live only for the request."""
import asyncio
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from time import perf_counter
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .candidate_store import CandidateStore
from .config import get_settings
from .discovery_policy import DiscoveryError, POLICIES, Provider, require_capability
from .job_normalization import canonical_application, clean, folded, location_parts, normalize_job, now_utc, web_url
from .matching.domain import SkillLexicon, load_rules
from .matching.engine import assess
from .matching.evidence import load_evidence
from .mcp.freehire_client import FreehireAuthenticationError, FreehireError, FreehireRateLimitError, FreehireUnavailableError
from .mcp.freehire_search import SearchFilters, SearchSession, make_client
from .mcp.hiringant_client import HiringAntClient


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Provider | Literal["both"]
    query: str = Field(min_length=1, max_length=120)
    city: str | None = Field(None, min_length=1, max_length=80)
    work_mode: Literal["remote", "hybrid", "onsite"] | None = None


class Detail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider
    job_id: Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")]


@dataclass
class Job:
    provider: Provider
    provider_id: str
    title: str | None
    company: str | None
    location: str | None
    source_url: str | None
    application_url: str | None
    vacancy_status: str = "unknown"
    possible_duplicates: list[str] = field(default_factory=list)

    @property
    def identity(self) -> str:
        return f"{self.provider}:{self.provider_id}"


def job_summary(provider: Provider, key: str, row: dict) -> Job:
    source = web_url(row.get("source_url")) or web_url(row.get("url"))
    application = web_url(row.get("apply_url"))
    return Job(provider, key, clean(row.get("title")), clean(row.get("company")), clean(row.get("location")),
               source, application)


@dataclass
class Page:
    jobs: list[Job]
    total: int | None
    has_more: bool | None
    lower_bound: bool = False


class Agent(Protocol):
    async def search(self, request: Search) -> Page: ...
    async def details(self, job_id: str) -> dict: ...


class FreehireAgent:
    @staticmethod
    def session() -> SearchSession:
        return SearchSession(make_client(get_settings()))

    async def search(self, request: Search) -> Page:
        session = self.session()
        await session.get_profile()
        result = await session.search(SearchFilters(
            query=request.query, cities=[request.city] if request.city else None,
            work_mode=request.work_mode, posted_within_days=get_settings().freehire_search_days, limit=20,
        ))
        return Page([job_summary("freehire", job.slug, job.data) for job in result.jobs], result.total,
                    result.total > 20 if result.total is not None and not result.total_is_lower_bound else None,
                    result.total_is_lower_bound)

    async def details(self, job_id: str) -> dict:
        return (await self.session().get_job(job_id)).data


class HiringAntAgent:
    def __init__(self, client: HiringAntClient) -> None:
        self.client = client

    async def search(self, request: Search) -> Page:
        args = {"query": request.query, "page": 1, "posted_within_days": 30}
        if request.city:
            args["location"] = request.city
        if request.work_mode:
            args["work_mode"] = request.work_mode
        result = await self.client.call("search_jobs", args)
        if not isinstance(result, dict) or not isinstance(rows := result.get("jobs"), list):
            raise DiscoveryError("invalid_provider_response")
        if (("total" in result and (type(result["total"]) is not int or result["total"] < 0))
                or ("has_more" in result and type(result["has_more"]) is not bool)
                or ("page" in result and (type(result["page"]) is not int or result["page"] != args["page"]))):
            raise DiscoveryError("invalid_provider_response")
        for row in rows:
            if (not isinstance(row, dict)
                    or not isinstance(key := row.get("job_id"), str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", key)):
                raise DiscoveryError("invalid_provider_response")
            if any(row.get(field) is not None and not isinstance(row[field], str)
                   for field in ("title", "company", "location")):
                raise DiscoveryError("invalid_provider_response")
            if any(row.get(field) is not None and web_url(row[field]) is None
                   for field in ("source_url", "url", "apply_url")):
                raise DiscoveryError("invalid_provider_response")
        jobs = [job_summary("hiringant", row["job_id"], row) for row in rows[:20]]
        return Page(jobs, result.get("total"), result.get("has_more"))

    async def details(self, job_id: str) -> dict:
        data = await self.client.call("get_job", {"job": job_id})
        if data.get("job_id") != job_id:
            raise DiscoveryError("invalid_provider_response")
        result = {**data, "employment_type": data.get("job_type"), "seniority": data.get("experience_level")}
        # The public schema encodes work mode in the location label.
        location = folded(data.get("location")) or ""
        result["work_mode"] = next((mode for mode in ("remote", "hybrid", "onsite")
                                    if location.endswith(f"({mode})")), None)
        return result


def flag_duplicates(first: list[Job], second: list[Job]) -> None:
    def signature(job: Job) -> tuple[str | None, ...]:
        location = re.sub(r"\s*\((?:remote|hybrid|onsite)\)$", "", folded(job.location) or "")
        _, _, normalized = location_parts(location)
        return folded(job.company), folded(job.title), normalized

    candidates = [(job, canonical_application(job.application_url), signature(job)) for job in second]
    for left in first:
        left_url = canonical_application(left.application_url)
        fields = signature(left)
        for right, right_url, right_fields in candidates:
            if (left_url and left_url == right_url) or (all(fields) and fields == right_fields):
                left.possible_duplicates.append(right.identity)
                right.possible_duplicates.append(left.identity)


def local_assessment(provider: Provider, row: dict, store: CandidateStore) -> dict:
    require_capability(provider, "local_matching")
    job = normalize_job(row)
    job.update(company=job["company_name"], vacancy_status="unknown")
    rules = load_rules()
    candidate = load_evidence(store, SkillLexicon(rules))
    result = assess(job, candidate, rules, SkillLexicon(rules, job["skills"]), datetime.now(timezone.utc))
    return {key: result[key] for key in ("eligibility", "disposition", "hard_failures", "uncertain_requirements",
                                        "preference_suitability", "score", "recommended_resume", "requirements")}


def _error(exc: Exception) -> DiscoveryError:
    if isinstance(exc, DiscoveryError):
        return exc
    if isinstance(exc, TimeoutError):
        return DiscoveryError("timeout")
    if isinstance(exc, FreehireAuthenticationError):
        return DiscoveryError("authentication_required")
    if isinstance(exc, FreehireRateLimitError):
        return DiscoveryError("rate_limited", int(exc.retry_after) if exc.retry_after is not None else None)
    if isinstance(exc, FreehireUnavailableError):
        return DiscoveryError("provider_unavailable")
    if isinstance(exc, FreehireError):
        return DiscoveryError("provider_error")
    return DiscoveryError("discovery_failed")


class Discovery:
    def __init__(self, agents: dict[Provider, Agent], timeouts: dict[Provider, float]) -> None:
        self.agents = agents
        self.timeouts = timeouts
        self.active: set[Provider] = set()
        self.availability: dict[Provider, str] = {}

    def status(self) -> list[dict]:
        return [dict(provider=provider, availability=self.availability.get(provider, "unchecked"), **asdict(policy))
                for provider, policy in POLICIES.items()]

    async def _execute(self, provider: Provider, capability: Literal["manual_search", "job_details"], operation):
        require_capability(provider, capability)
        if provider in self.active:
            raise DiscoveryError("provider_busy")
        self.active.add(provider)
        task = None
        try:
            task = asyncio.create_task(operation(self.agents[provider]), name=f"discovery-provider-{provider}")
            async with asyncio.timeout(self.timeouts[provider]):
                result = await asyncio.shield(task)
            self.availability[provider] = "reachable"
            return result
        except Exception as exc:
            failure = _error(exc)
            if failure.code not in {"client_pacing", "provider_busy"}:
                self.availability[provider] = failure.code
            raise DiscoveryError(failure.code, failure.retry_after) from None
        finally:
            try:
                if task is not None:
                    if not task.done():
                        task.cancel()
                    # A disconnect can follow a deadline while the SDK is still
                    # closing. Only the first cancellation reaches that task.
                    settled = asyncio.gather(task, return_exceptions=True)
                    interrupted = False
                    while not settled.done():
                        try:
                            await asyncio.shield(settled)
                        except asyncio.CancelledError:
                            interrupted = True
                    if interrupted:
                        raise asyncio.CancelledError
            finally:
                self.active.remove(provider)

    async def _search(self, provider: Provider, request: Search) -> dict:
        started = now_utc()
        clock = perf_counter()
        failure = None
        page = Page([], None, None)

        async def validated_search(agent: Agent) -> Page:
            result = await agent.search(request)
            try:
                if (not isinstance(result, Page) or not isinstance(result.jobs, list)
                        or (result.total is not None and (type(result.total) is not int or result.total < 0))
                        or (result.has_more is not None and type(result.has_more) is not bool)
                        or type(result.lower_bound) is not bool):
                    raise ValueError
                unique = {}
                for job in result.jobs:
                    if (not isinstance(job, Job) or job.provider != provider
                            or not isinstance(job.provider_id, str) or not job.provider_id.strip()
                            or job.vacancy_status not in {"unknown", "open", "closed", "not_found"}
                            or not isinstance(job.possible_duplicates, list) or job.possible_duplicates):
                        raise ValueError
                    job.provider_id.encode()
                    for value in (job.title, job.company, job.location, job.source_url, job.application_url):
                        if value is not None:
                            if not isinstance(value, str):
                                raise ValueError
                            value.encode()
                    if any(url is not None and web_url(url) is None for url in (job.source_url, job.application_url)):
                        raise ValueError
                    unique[job.identity] = Job(provider, job.provider_id, job.title, job.company, job.location,
                                               job.source_url, job.application_url, job.vacancy_status)
                return Page(list(unique.values()), result.total, result.has_more, result.lower_bound)
            except Exception:
                raise DiscoveryError("invalid_provider_response") from None

        try:
            page = await self._execute(provider, "manual_search", validated_search)
        except DiscoveryError as exc:
            failure = {"code": exc.code, "retry_after": exc.retry_after}
        return dict(provider=provider, status="failed" if failure else "succeeded", started_at=started,
                    completed_at=now_utc(), duration_seconds=round(perf_counter() - clock, 3),
                    reported_total=page.total, total_is_lower_bound=page.lower_bound, has_more=page.has_more,
                    count=len(page.jobs), jobs=page.jobs, error=failure)

    async def search(self, request: Search) -> dict:
        started = perf_counter()
        providers = ("freehire", "hiringant") if request.provider == "both" else (request.provider,)
        results = await asyncio.gather(*(self._search(provider, request) for provider in providers))
        if len(results) == 2:
            flag_duplicates(results[0]["jobs"], results[1]["jobs"])
        return {"agents": results, "configuration": request.model_dump(),
                "duration_seconds": round(perf_counter() - started, 3)}

    async def details(self, request: Detail) -> dict:
        return await self._execute(request.provider, "job_details", lambda agent: agent.details(request.job_id))


service = Discovery({"freehire": FreehireAgent(), "hiringant": HiringAntAgent(HiringAntClient())},
                    {"freehire": 45, "hiringant": 12})
