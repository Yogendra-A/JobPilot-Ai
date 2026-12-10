"""Official career portal, public ATS (Greenhouse/Lever/Ashby), and bounded Freehire discovery."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Literal
from urllib.parse import urljoin

from ..config import get_settings
from ..discovery_policy import require_capability
from ..job_normalization import clean, now_utc
from ..mcp.freehire_client import FreehireError
from ..mcp.freehire_search import SearchFilters, SearchSession, make_client
from .outbound import OutboundBlockedError, SafeHttpClient, validate_outbound_url
from .spreadsheet import detect_ats

VacancyStatus = Literal["verified_active", "unverified", "closed", "inaccessible", "unknown"]

_CLOSED_PATTERNS = re.compile(
    r"\b(job (?:is |has been )?closed|no longer accepting applications|position (?:has been )?filled|"
    r"posting expired|this job is no longer available)\b",
    re.IGNORECASE,
)
_AUTH_BOT_PATTERNS = re.compile(
    r"\b(captcha|verify you are human|access denied|sign in to continue|cloudflare)\b",
    re.IGNORECASE,
)
_JOB_HREF_HINT = re.compile(r"/(jobs?|careers?|openings?|positions?|roles?|apply)(/|$|\?)", re.IGNORECASE)


@dataclass
class DiscoveredVacancy:
    company_name: str
    watchlist_id: int | None
    title: str
    location: str | None
    description: str
    application_url: str | None
    source_url: str | None
    source_kind: Literal["greenhouse", "lever", "ashby", "career_portal", "freehire_mcp", "direct_url"]
    vacancy_status: VacancyStatus
    evidence: list[str] = field(default_factory=list)
    posted_at: str | None = None
    employment_type: str | None = None
    work_mode: str | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


class _PortalHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.json_ld: list[str] = []
        self._in_a = False
        self._a_href: str | None = None
        self._a_text: list[str] = []
        self._in_ld = False
        self._ld_buf: list[str] = []
        self._text_buf: list[str] = []
        self._skip_text = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "a" and attr_map.get("href"):
            self._in_a = True
            self._a_href = attr_map["href"]
            self._a_text = []
        elif tag == "script":
            stype = (attr_map.get("type") or "").lower()
            if stype == "application/ld+json":
                self._in_ld = True
                self._ld_buf = []
            else:
                self._skip_text = True
        elif tag == "style":
            self._skip_text = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_a:
            if self._a_href:
                self.links.append((self._a_href, clean(" ".join(self._a_text)) or ""))
            self._in_a = False
            self._a_href = None
        elif tag == "script":
            if self._in_ld:
                self.json_ld.append("".join(self._ld_buf))
                self._in_ld = False
            self._skip_text = False
        elif tag == "style":
            self._skip_text = False

    def handle_data(self, data: str) -> None:
        if self._in_a:
            self._a_text.append(data)
        if self._in_ld:
            self._ld_buf.append(data)
        elif not self._skip_text:
            self._text_buf.append(data)

    @property
    def visible_text(self) -> str:
        return " ".join(self._text_buf)


def _strip_html(raw: str) -> str:
    parser = _PortalHtmlParser()
    parser.feed(raw or "")
    return clean(parser.visible_text) or ""


def verify_html_vacancy(status_code: int, html: str, url: str) -> tuple[VacancyStatus, list[str], list[dict[str, Any]]]:
    """Classify vacancy status from HTTP status + positive HTML/JSON-LD evidence."""
    if status_code in {404, 410}:
        return "closed", [f"HTTP {status_code} returned for {url}."], []
    if status_code in {401, 403, 429} or status_code >= 500:
        return "inaccessible", [f"HTTP {status_code} blocked or unavailable."], []
    if status_code != 200:
        return "unknown", [f"Unexpected HTTP {status_code}."], []

    parser = _PortalHtmlParser()
    parser.feed(html or "")
    text = parser.visible_text
    if _CLOSED_PATTERNS.search(text):
        return "closed", ["Page contains explicit closed/expired posting text."], []
    if _AUTH_BOT_PATTERNS.search(text) and len(text) < 2500:
        return "inaccessible", ["Page requires authentication or anti-bot verification."], []

    postings: list[dict[str, Any]] = []
    for raw_ld in parser.json_ld:
        try:
            data = json.loads(raw_ld)
        except ValueError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                postings.append(item)
    if postings:
        return "verified_active", ["Structured JSON-LD JobPosting found."], postings
    return "unverified", ["HTTP 200 returned without positive JobPosting or ATS listing evidence."], []


async def fetch_greenhouse(
    client: SafeHttpClient, company_name: str, watchlist_id: int | None, token: str, *, limit: int = 25
) -> list[DiscoveredVacancy]:
    url = f"https://api.greenhouse.io/v1/boards/{token}/jobs"
    resp = await client.get(url)
    if resp.status_code != 200:
        raise OutboundBlockedError(f"Greenhouse board returned HTTP {resp.status_code}.")
    payload = json.loads(resp.text)
    jobs_data = payload.get("jobs") if isinstance(payload, dict) else []
    results: list[DiscoveredVacancy] = []
    for item in (jobs_data or [])[:limit]:
        if not isinstance(item, dict):
            continue
        title = clean(item.get("title"))
        abs_url = item.get("absolute_url")
        if not title or not abs_url:
            continue
        loc = clean((item.get("location") or {}).get("name") if isinstance(item.get("location"), dict) else None)
        desc = _strip_html(item.get("content") or "")
        results.append(
            DiscoveredVacancy(
                company_name=company_name,
                watchlist_id=watchlist_id,
                title=title,
                location=loc,
                description=desc,
                application_url=abs_url,
                source_url=abs_url,
                source_kind="greenhouse",
                vacancy_status="verified_active",
                evidence=[f"Greenhouse public API board '{token}' active listing."],
                posted_at=item.get("updated_at"),
                raw_metadata={"ats": "greenhouse", "board_token": token, "job_id": item.get("id")},
            )
        )
    return results


async def fetch_lever(
    client: SafeHttpClient, company_name: str, watchlist_id: int | None, token: str, *, limit: int = 25
) -> list[DiscoveredVacancy]:
    url = f"https://api.lever.co/v0/postings/{token}?mode=json"
    resp = await client.get(url)
    if resp.status_code != 200:
        raise OutboundBlockedError(f"Lever board returned HTTP {resp.status_code}.")
    payload = json.loads(resp.text)
    if not isinstance(payload, list):
        return []
    results: list[DiscoveredVacancy] = []
    for item in payload[:limit]:
        if not isinstance(item, dict):
            continue
        title = clean(item.get("text"))
        hosted_url = item.get("hostedUrl") or item.get("applyUrl")
        if not title or not hosted_url:
            continue
        cats = item.get("categories") if isinstance(item.get("categories"), dict) else {}
        loc = clean(cats.get("location"))
        emp = clean(cats.get("commitment"))
        desc = clean(item.get("descriptionPlain")) or _strip_html(item.get("description") or "")
        results.append(
            DiscoveredVacancy(
                company_name=company_name,
                watchlist_id=watchlist_id,
                title=title,
                location=loc,
                description=desc or "",
                application_url=item.get("applyUrl") or hosted_url,
                source_url=hosted_url,
                source_kind="lever",
                vacancy_status="verified_active",
                evidence=[f"Lever public API board '{token}' active listing."],
                employment_type=emp,
                raw_metadata={"ats": "lever", "board_token": token, "job_id": item.get("id")},
            )
        )
    return results


async def fetch_ashby(
    client: SafeHttpClient, company_name: str, watchlist_id: int | None, token: str, *, limit: int = 25
) -> list[DiscoveredVacancy]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{token}"
    resp = await client.get(url)
    if resp.status_code != 200:
        raise OutboundBlockedError(f"Ashby board returned HTTP {resp.status_code}.")
    payload = json.loads(resp.text)
    jobs_data = payload.get("jobs") if isinstance(payload, dict) else []
    results: list[DiscoveredVacancy] = []
    for item in (jobs_data or [])[:limit]:
        if not isinstance(item, dict):
            continue
        if item.get("isListed") is False:
            continue
        title = clean(item.get("title"))
        job_url = item.get("jobUrl") or item.get("applyUrl")
        if not title or not job_url:
            continue
        loc = clean(item.get("location"))
        desc = clean(item.get("descriptionPlain")) or _strip_html(item.get("descriptionHtml") or "")
        results.append(
            DiscoveredVacancy(
                company_name=company_name,
                watchlist_id=watchlist_id,
                title=title,
                location=loc,
                description=desc or "",
                application_url=item.get("applyUrl") or job_url,
                source_url=job_url,
                source_kind="ashby",
                vacancy_status="verified_active",
                evidence=[f"Ashby public API board '{token}' active listing."],
                posted_at=item.get("publishedAt"),
                employment_type=clean(item.get("employmentType")),
                work_mode="remote" if item.get("isRemote") else None,
                raw_metadata={"ats": "ashby", "board_token": token, "job_id": item.get("id")},
            )
        )
    return results


async def inspect_career_portal(
    client: SafeHttpClient,
    company_name: str,
    watchlist_id: int | None,
    careers_url: str,
    *,
    limit: int = 15,
) -> tuple[list[DiscoveredVacancy], list[str]]:
    """Inspect an official career portal safely for ATS embeds, JSON-LD JobPostings, or job links."""
    notes: list[str] = []
    resp = await client.get(careers_url)
    status, evidence, ld_postings = verify_html_vacancy(resp.status_code, resp.text, careers_url)
    if status in {"closed", "inaccessible"}:
        notes.extend(evidence)
        return [], notes

    results: list[DiscoveredVacancy] = []
    for item in ld_postings[:limit]:
        title = clean(item.get("title"))
        if not title:
            continue
        loc = None
        if isinstance(item.get("jobLocation"), dict):
            addr = item["jobLocation"].get("address")
            if isinstance(addr, dict):
                loc = clean(", ".join(filter(None, [addr.get("addressLocality"), addr.get("addressCountry")])))
        results.append(
            DiscoveredVacancy(
                company_name=company_name,
                watchlist_id=watchlist_id,
                title=title,
                location=loc,
                description=_strip_html(item.get("description") or ""),
                application_url=item.get("url") or careers_url,
                source_url=careers_url,
                source_kind="career_portal",
                vacancy_status="verified_active",
                evidence=["JSON-LD JobPosting extracted from official career portal."],
                posted_at=item.get("datePosted"),
                raw_metadata={"portal_url": careers_url, "checked_at": now_utc()},
            )
        )
    if results:
        return results, notes

    parser = _PortalHtmlParser()
    parser.feed(resp.text or "")
    discovered_ats: set[tuple[str, str]] = set()
    candidate_links: list[tuple[str, str]] = []
    for href, anchor_text in parser.links:
        joined = urljoin(resp.url, href)
        try:
            validated = validate_outbound_url(joined, resolve_dns=False)
        except OutboundBlockedError:
            continue
        provider, token = detect_ats(validated)
        if provider in {"greenhouse", "lever", "ashby"} and token:
            discovered_ats.add((provider, token))
        elif _JOB_HREF_HINT.search(validated) and len(anchor_text) >= 4:
            candidate_links.append((validated, anchor_text))

    for provider, token in sorted(discovered_ats)[:2]:
        try:
            if provider == "greenhouse":
                results.extend(await fetch_greenhouse(client, company_name, watchlist_id, token, limit=limit))
            elif provider == "lever":
                results.extend(await fetch_lever(client, company_name, watchlist_id, token, limit=limit))
            elif provider == "ashby":
                results.extend(await fetch_ashby(client, company_name, watchlist_id, token, limit=limit))
        except (OutboundBlockedError, ValueError) as exc:
            notes.append(f"Embedded {provider} board '{token}' failed: {exc}")

    if not results and candidate_links:
        seen_urls: set[str] = set()
        for link_url, link_title in candidate_links:
            if link_url in seen_urls:
                continue
            seen_urls.add(link_url)
            results.append(
                DiscoveredVacancy(
                    company_name=company_name,
                    watchlist_id=watchlist_id,
                    title=link_title[:160],
                    location=None,
                    description="",
                    application_url=link_url,
                    source_url=link_url,
                    source_kind="career_portal",
                    vacancy_status="unverified",
                    evidence=["Portal link discovered; individual posting not yet verified."],
                    raw_metadata={"portal_url": careers_url},
                )
            )
            if len(results) >= limit:
                break
    elif not results:
        notes.extend(evidence)

    return results, notes


async def search_freehire_company(company_name: str, watchlist_id: int | None, *, limit: int = 10) -> list[DiscoveredVacancy]:
    """Bounded Freehire MCP company search (HiringAnt excluded by policy)."""
    require_capability("freehire", "manual_search")
    session = SearchSession(make_client(get_settings()), max_pages=1)
    try:
        await session.discover()
        page = await session.search_page(SearchFilters(query=company_name, limit=limit), 0)
    except FreehireError:
        return []
    results: list[DiscoveredVacancy] = []
    for row in (page.get("jobs") or [])[:limit]:
        if not isinstance(row, dict):
            continue
        title = clean(row.get("title"))
        if not title:
            continue
        results.append(
            DiscoveredVacancy(
                company_name=clean(row.get("company")) or company_name,
                watchlist_id=watchlist_id,
                title=title,
                location=clean(row.get("location")),
                description=clean(row.get("description")) or "",
                application_url=row.get("apply_url") or row.get("freehire_url"),
                source_url=row.get("freehire_url") or row.get("apply_url"),
                source_kind="freehire_mcp",
                vacancy_status="verified_active" if row.get("vacancy_status") == "open" else "unverified",
                evidence=["Bounded Freehire MCP company search."],
                posted_at=row.get("posted_at"),
                employment_type=clean(row.get("employment_type")),
                work_mode=clean(row.get("work_mode")),
                raw_metadata={"slug": row.get("slug"), "catalog_source": row.get("catalog_source")},
            )
        )
    return results
