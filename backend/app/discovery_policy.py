"""Provider policy shared by transient discovery and existing ingestion entry points."""
from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import Literal, Mapping
from unicodedata import normalize
from urllib.parse import unquote

from .web_urls import parse_web_url

Provider = Literal["freehire", "hiringant"]
Capability = Literal["manual_search", "job_details", "persistent_ingestion", "scheduled_execution",
                     "local_matching", "vacancy_verification"]


@dataclass(frozen=True)
class Policy:
    name: str
    authentication: str
    manual_search: bool = True
    job_details: bool = True
    persistent_ingestion: bool = True
    scheduled_execution: bool = True
    local_matching: bool = True
    vacancy_verification: bool = True
    restriction: str | None = None


POLICIES = MappingProxyType({
    "freehire": Policy("Freehire", "existing_credentials"),
    "hiringant": Policy(
        "HiringAnt", "public", persistent_ingestion=False, scheduled_execution=False,
        vacancy_verification=False,
        restriction="Temporary results only. Persistent ingestion and scheduling are unavailable because provider permissions are unverified.",
    ),
})


class DiscoveryError(Exception):
    def __init__(self, code: str, retry_after: int | None = None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def require_capability(provider: Provider, capability: Capability) -> None:
    policy = POLICIES.get(provider)
    if policy is None or not getattr(policy, capability):
        raise DiscoveryError("provider_policy_denied")


PERSISTENCE_MESSAGE = "HiringAnt jobs are temporary and cannot be saved."
_PROVIDER_FIELDS = ("provider", "provider_name", "agent_id", "source", "catalog_source", "integration_source")
_ID_FIELDS = ("id", "identity", "job_id", "provider_id", "listing_id", "freehire_slug", "slug")
_URL_FIELDS = ("url", "source_url", "listing_url", "apply_url", "application_url", "freehire_url",
               "canonical_application_url")
_METADATA_FIELDS = ("provenance", "provider_metadata", "metadata", "job_snapshot", "details")


class RestrictedPersistence(DiscoveryError):
    def __init__(self, message: str = PERSISTENCE_MESSAGE) -> None:
        super().__init__("restricted_provider_persistence")
        self.message = message


def _hiringant_label(value: object) -> bool:
    if not isinstance(value, str):
        return False
    compact = re.sub(r"[^a-z0-9]", "", normalize("NFKC", value).casefold())
    return compact in {"hiringant", "hiringantai", "hiringantjobs", "hiringantpublic", "hiringantmcp",
                       "hiringantpublicmcp", "hiringantmcppublic", "hiringantjobspublic"}


def _looks_like_url(value: object) -> bool:
    return isinstance(value, str) and (
        "://" in value or value.lstrip().lower().startswith(("//", "http:", "https:"))
        or bool(re.match(r"^[^\s/:|]+\.[^\s/:|]+(?::[0-9]+)?/", value.strip()))
    )


def _hiringant_url(value: object) -> bool:
    if value is None or value == "":
        return False
    try:
        parsed = parse_web_url(value, allow_host_forms=True)
    except ValueError:
        raise RestrictedPersistence("A structured vacancy URL has an invalid or ambiguous authority.") from None
    host = parsed.host.removesuffix(".")
    if host != "hiringant.ai" and not host.endswith(".hiringant.ai"):
        return False
    segments = unquote(parsed.path or "").casefold().split("/")
    return any(segment in {"jobs", "job", "apply", "job-postings"} for segment in segments)


def require_job_persistence(*records: Mapping) -> None:
    """Check structured provenance before a vacancy is copied into durable storage."""
    pending = list(records)
    seen: set[int] = set()
    while pending:
        record = pending.pop()
        if id(record) in seen:
            continue
        seen.add(id(record))
        identifiers = (record.get(field) for field in _ID_FIELDS)
        if (any(_hiringant_label(value) or (_looks_like_url(value) and _hiringant_url(value))
                for value in (record.get(field) for field in _PROVIDER_FIELDS))
                or any(isinstance(value, str) and (
                    _hiringant_label(re.split(r"[:/|]", value, maxsplit=1)[0])
                    or (_looks_like_url(value) and _hiringant_url(value))
                ) for value in identifiers)
                or any(_hiringant_url(record.get(field)) for field in _URL_FIELDS)):
            try:
                require_capability("hiringant", "persistent_ingestion")
            except DiscoveryError:
                raise RestrictedPersistence() from None
        pending.extend(value for field in _METADATA_FIELDS if isinstance(value := record.get(field), Mapping))
