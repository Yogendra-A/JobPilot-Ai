"""Manual, source-backed research. External URLs are opened by the user."""
from time import perf_counter
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal, Protocol
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import insert, select, update

from .candidate_api import PrivateRoute, Store
from .candidate_store import CandidateError
from .config import get_settings
from .mcp.freehire_client import FreehireError
from .mcp.freehire_search import make_client
from .job_normalization import folded, now_utc
from .schema_v1 import companies, jobs
from .schema_v5 import records
from .schema_v6 import research
from .tracker_api import Pipeline
from .tracker_models import Contact, Input, Link, Name, Notes

router = APIRouter(prefix="/api/research", route_class=PrivateRoute)


class Provider(Protocol):
    name: str

    def suggestions(self, employer: str, role: str) -> list[dict]: ...


class ManualProvider:
    name = "manual"

    def suggestions(self, employer: str, role: str) -> list[dict]:
        return [{"query": query, "url": "https://www.google.com/search?" + urlencode({"q": query})}
                for focus in ("careers recruiting contact", "talent acquisition", "technical recruiter",
                              "campus hiring", role + " hiring manager")
                for query in [f'"{employer}" {focus}']]


def provider() -> Provider:
    return ManualProvider()


ResearchProvider = Annotated[Provider, Depends(provider)]


class Evidence(Input):
    source_url: Link
    source_title: Name | None = None
    excerpt: Annotated[str, Field(min_length=1, max_length=2000)]
    notes: Notes | None = None


class CompanyEvidence(Evidence):
    employer: Name
    website: Link | None = None
    careers: Link | None = None
    profile_url: Link | None = None
    recruiting_page: Link | None = None
    industry: Name | None = None
    size: Name | None = None
    recruiting_email: Name | None = None
    reviewed_identity: bool = False


class Candidate(Evidence):
    name: Name
    employer: Name
    role: Name
    department: Name | None = None
    location: Name | None = None
    profile_url: Link | None = None
    email: Name | None = None
    published_email: bool = False
    vacancy_evidence: bool = False


class Review(Input):
    confirmed_identity: bool


class Attach(Input):
    application_id: int = Field(gt=0)


class Outreach(Input):
    event: Literal["identified", "connection_sent", "message_sent", "email_sent", "response_received",
                   "referral_offered", "follow_up_due", "follow_up_completed"]
    confirmed: Literal[True]
    notes: Notes | None = None


class Draft(Input):
    material: Literal["connection", "recruiter", "referral", "manager", "founder", "email", "followup", "thanks"]


def listing(db, job_id):
    row = db.execute(select(jobs, companies.c.name.label("employer"), companies.c.freehire_slug.label("company_slug"))
                     .join(companies).where(jobs.c.id == job_id)).mappings().one_or_none()
    if row is None:
        raise CandidateError("catalog_employer_required", 404)
    return row


def rows(db, **filters):
    query = select(research).where(*(research.c[key] == value for key, value in filters.items()))
    return [dict(row) for row in db.execute(query.order_by(research.c.id.desc())).mappings()]


def item(db, cid):
    result = rows(db, id=cid, kind="contact")
    if not result:
        raise CandidateError("research_contact_not_found", 404)
    return result[0]


def add(db, kind, company_id, job_id, payload):
    return db.scalar(insert(research).values(kind=kind, company_id=company_id, job_id=job_id,
                                            payload=payload, created_at=now_utc()).returning(research.c.id))


def score(data, job, approved=False):
    role = data["role"].casefold()
    relevant = any(term in role for term in ("recruit", "talent acquisition", "hiring", "human resources"))
    factors = {"employer identity reviewed": 30 if approved else 0,
               "professional recruiting role": 25 if relevant else 0,
               "early career recruiting": 15 if relevant and any(word in role for word in ("campus", "early career")) else 0,
               "department overlap": 10 if data.get("department") and data["department"].casefold() in (job["title"] or "").casefold() else 0,
               "location overlap": 5 if data.get("location") and data["location"].casefold() in (job["original_location"] or "").casefold() else 0,
               "job-specific evidence supplied": 15 if data.get("vacancy_evidence") else 0}
    return {"score": sum(factors.values()), "factors": factors}


def present(row, job, days=30):
    data = row["payload"]
    stale = datetime.fromisoformat(data.get("verified_at") or row["created_at"]) < datetime.now(timezone.utc) - timedelta(days=days)
    return {**row, "verification": "STALE" if stale else data["verification"],
            **score(data, job, data["verification"] == "USER_CONFIRMED" and not stale)}


def profile_key(value):
    if not value:
        return None
    parsed = urlsplit(value)
    return (parsed.hostname.removeprefix("www."), parsed.path.rstrip("/"))


@router.get("/providers")
def providers():
    return [{"id": "manual", "automated": False, "label": "Manual public-source review"},
            {"id": "freehire", "automated": True, "label": "Freehire employer metadata"}]


@router.get("/jobs/{job_id}/contacts")
def workspace(tracker: Pipeline, source: ResearchProvider, job_id: int, freshness_days: int = 30):
    with tracker.engine.connect() as db:
        job = listing(db, job_id)
        return {"company": job["employer"], "company_id": job["company_id"], "slug": job["company_slug"],
                "title": job["title"], "application_url": job["application_url"],
                "instructions": job["application_requirements"] or [],
                "suggestions": source.suggestions(job["employer"], job["title"] or ""),
                "research": rows(db, company_id=job["company_id"], kind="company"),
                "contacts": [present(row, job, min(365, max(1, freshness_days))) for row in rows(db, job_id=job_id, kind="contact")]}


@router.post("/jobs/{job_id}/discover")
def discover(tracker: Pipeline, source: ResearchProvider, job_id: int):
    with tracker.write() as db:
        job = listing(db, job_id)
        result = {"provider": source.name, "started_at": now_utc(), "retrieved": 0, "verified": 0,
                  "unverified": 0, "failures": 0, "duration_seconds": 0,
                  "suggestions": source.suggestions(job["employer"], job["title"] or "")}
        result["completed_at"] = now_utc()
        return {**result, "run_id": add(db, "run", job["company_id"], job_id, result)}


@router.get("/runs")
def runs(tracker: Pipeline):
    with tracker.engine.connect() as db:
        return rows(db, kind="run")[:100]


@router.get("/companies/{company_id}")
def company(tracker: Pipeline, company_id: int):
    with tracker.engine.connect() as db:
        return rows(db, company_id=company_id, kind="company")


@router.post("/companies/{company_id}", status_code=201)
def document_company(tracker: Pipeline, company_id: int, request: CompanyEvidence):
    if request.recruiting_email:
        Contact(name=request.employer, email=request.recruiting_email)
        if not request.reviewed_identity or request.recruiting_email.casefold() not in request.excerpt.casefold():
            raise CandidateError("published_business_email_evidence_required", 422)
    with tracker.write() as db:
        employer = db.scalar(select(companies.c.name).where(companies.c.id == company_id))
        if not employer:
            raise CandidateError("company_not_found", 404)
        classification = ("CONFLICTING" if folded(employer) != folded(request.employer)
                          else "USER_CONFIRMED" if request.reviewed_identity else "UNVERIFIED")
        return {"id": add(db, "company", company_id, None, request.model_dump() | {"verification": classification})}


@router.post("/jobs/{job_id}/contacts", status_code=201)
def suggest_contact(tracker: Pipeline, job_id: int, request: Candidate):
    if request.email and (not request.published_email or request.email.casefold() not in request.excerpt.casefold()):
        raise CandidateError("published_business_email_evidence_required", 422)
    contact = Contact(name=request.name, email=request.email, linkedin_url=request.profile_url)
    with tracker.write() as db:
        job = listing(db, job_id)
        data = request.model_dump() | {"email": contact.email, "approval": "pending",
               "verification": "UNVERIFIED" if folded(job["employer"]) == folded(request.employer) else "CONFLICTING"}
        duplicate = []
        for existing in rows(db, company_id=job["company_id"], kind="contact"):
            other = existing["payload"]
            if ((request.profile_url and profile_key(request.profile_url) == profile_key(other.get("profile_url")))
                or (request.email and request.email.casefold() == (other.get("email") or "").casefold())
                or folded(request.name) == folded(other["name"])):
                duplicate.append(existing["id"])
        data["possible_duplicates"] = duplicate
        return {"id": add(db, "contact", job["company_id"], job_id, data), "possible_duplicates": duplicate}


@router.get("/contacts/{cid}")
def detail(tracker: Pipeline, cid: int):
    with tracker.engine.connect() as db:
        contact = item(db, cid)
        history = [row for row in rows(db, job_id=contact["job_id"], kind="outreach") if row["payload"]["contact_id"] == cid]
        return present(contact, listing(db, contact["job_id"])) | {"history": history}


@router.post("/contacts/{cid}/approve")

def review(tracker: Pipeline, cid: int, request: Review):
    if not request.confirmed_identity:
        raise CandidateError("identity_confirmation_required", 422)
    with tracker.write() as db:
        row = item(db, cid)
        data = dict(row["payload"])
        if request.confirmed_identity and data["verification"] == "CONFLICTING":
            raise CandidateError("employer_conflict_requires_corrected_evidence", 409)
        data["approval"] = "approved" if request.confirmed_identity else "dismissed"
        if request.confirmed_identity:
            data.update(verification="USER_CONFIRMED", verified_at=now_utc())
        db.execute(update(research).where(research.c.id == cid).values(payload=data))
        return data


@router.post("/contacts/{cid}/dismiss")
def dismiss(tracker: Pipeline, cid: int):
    with tracker.write() as db:
        row = item(db, cid)
        db.execute(update(research).where(research.c.id == cid).values(
            payload=row["payload"] | {"approval": "dismissed"}))
        return {"dismissed": True}


@router.post("/contacts/{cid}/link")
def link(tracker: Pipeline, cid: int, request: Attach):
    with tracker.write() as db:
        row = item(db, cid)
        data = row["payload"]
        app = tracker.get(db, request.application_id)
        if data["approval"] != "approved" or app["job_id"] != row["job_id"]:
            raise CandidateError("approved_contact_and_matching_application_required", 409)
        if db.scalar(select(records.c.id).where(records.c.application_id == app["id"],
                     records.c.kind == "contact", records.c.payload["research_id"].as_integer() == cid)):
            raise CandidateError("contact_already_linked", 409)
        snapshot = Contact(name=data["name"], company=data["employer"], role=data["role"], email=data["email"],
                           linkedin_url=data["profile_url"], source=data.get("source_title") or "Public research source").model_dump()
        stamp = now_utc()
        db.execute(insert(records).values(kind="contact", application_id=app["id"], created_at=stamp,
                   updated_at=stamp, payload=snapshot | {"research_id": cid}))
        tracker.event(db, app["id"], "research_contact_linked", refs={"contact_id": cid})
        tracker.save(db, app, {})
        db.execute(update(research).where(research.c.id == cid).values(
            payload=data | {"application_ids": sorted(set(data.get("application_ids", []) + [app["id"]]))}))
        return {"linked": True}


@router.post("/contacts/{cid}/outreach", status_code=201)
def record_outreach(tracker: Pipeline, cid: int, request: Outreach):
    with tracker.write() as db:
        row = item(db, cid)
        if row["payload"]["approval"] != "approved":
            raise CandidateError("approved_contact_required", 409)
        event_id = add(db, "outreach", row["company_id"], row["job_id"], request.model_dump() | {"contact_id": cid})
        for app_id in row["payload"].get("application_ids", []):
            tracker.event(db, app_id, "outreach_" + request.event, notes=request.notes, refs={"contact_id": cid})
        return {"id": event_id}


@router.post("/contacts/{cid}/draft")
def outreach_draft(tracker: Pipeline, store: Store, cid: int, request: Draft):
    with tracker.engine.connect() as db:
        row = item(db, cid)
        job = listing(db, row["job_id"])
    data = row["payload"]
    if data["approval"] != "approved" or present(row, job)["verification"] == "STALE":
        raise CandidateError("current_approved_contact_required", 409)
    role = f"{job['title']} role at {job['employer']}"
    opening = {
        "connection": f"I’m interested in the {role} and would like to connect.",
        "recruiter": f"I’m interested in the {role}. Is there an official recruiting channel for questions about the opening?",
        "referral": f"I’m considering the {role}. If you’re comfortable sharing how referrals work there, I’d appreciate your guidance.",
        "manager": f"I’m interested in the {role}. Could you point me to any public information about the team and its work?",
        "founder": f"I’m interested in the {role} and would appreciate a pointer to the official hiring process.",
        "email": f"I’m interested in the {role}. Could you point me to the best recruiting channel for this opening?",
        "followup": f"I wanted to check whether there are any updates you can share about the {role}.",
        "thanks": f"Thank you for your time. I appreciate any guidance you can share about the {role}.",
    }[request.material]
    profile = store.profile()
    skills = [skill["original_name"] for skill in profile["profile"]["skills"]
              if skill.get("verification") == "confirmed"
              and folded(skill["original_name"]) in {folded(term) for term in (job["skills"] or [])}]
    qualification = f" My skills include {', '.join(skills[:2])}." if skills and request.material != "connection" else ""
    return {"text": f"Hi {data['name']},\n\n{opening}{qualification}", "provider": "deterministic-local",
            "qualification_evidence": skills[:2] if qualification else []}


@router.post("/jobs/{job_id}/freehire")
async def freehire_company(tracker: Pipeline, job_id: int):
    with tracker.engine.connect() as db:
        job = dict(listing(db, job_id))
    slug = job["company_slug"]
    if not slug:
        raise CandidateError("freehire_company_slug_required", 422)
    stamp, start = now_utc(), perf_counter()
    run = {"provider": "freehire", "started_at": stamp, "retrieved": 0, "verified": 0,
           "unverified": 0, "failures": 0, "error": None, "sources": []}
    evidence = None
    try:
        client = make_client(get_settings())
        tools = await client.list_tools()
        if not any(tool.name == "get_company" and "slug" in tool.inputSchema.get("properties", {}) for tool in tools):
            raise CandidateError("company_tool_schema_unavailable", 422)
        result = await client.call_tool("get_company", {"slug": slug})
        data = result.structuredContent
        if result.isError or not isinstance(data, dict) or data.get("slug") != slug or folded(data.get("name")) != folded(job["employer"]):
            raise CandidateError("freehire_company_identity_unconfirmed", 409)
        source = data.get("url") or ""
        parsed = urlsplit(source)
        if parsed.scheme != "https" or parsed.netloc not in {"freehire.me", "www.freehire.me"}:
            raise CandidateError("invalid_freehire_source", 422)
        evidence = {"employer": job["employer"], "source_url": source, "profile_url": source,
                    "excerpt": str(data.get("tagline") or "Employer profile in Freehire")[:2000],
                    "industry": data.get("industries"), "verification": "PUBLIC_PROFESSIONAL_SOURCE"}
        run.update(retrieved=1, unverified=1, sources=[source])
    except FreehireError as exc:
        run.update(failures=1, error=type(exc).__name__)
    except CandidateError as exc:
        run.update(failures=1, error=exc.code)
    run.update(completed_at=now_utc(), duration_seconds=round(perf_counter() - start, 3))
    with tracker.write() as db:
        if evidence:
            add(db, "company", job["company_id"], job_id, evidence)
        return {**run, "run_id": add(db, "run", job["company_id"], job_id, run)}

class SavedOutreach(Draft):
    text: Annotated[str, Field(min_length=1,max_length=20000)]
    application_id: int | None = Field(None,gt=0)


def source_version(payload):
    from .matching.domain import digest
    return digest({key:payload.get(key) for key in ("name","role","employer","profile_url","email",
                  "source_url","excerpt","verification","approval","verified_at")})


def saved_outreach(db, row):
    return [entry for entry in rows(db,job_id=row["job_id"],kind="outreach_draft")
            if entry["payload"]["contact_id"]==row["id"]]


@router.get("/contacts/{cid}/drafts")
def outreach_versions(tracker: Pipeline,cid: int):
    with tracker.engine.connect() as db:
        contact = item(db,cid)
        source = source_version(contact["payload"])
        stale = present(contact,listing(db,contact["job_id"]))["verification"]=="STALE"
        return [entry | {"stale":stale or entry["payload"]["source_version"]!=source}
                for entry in saved_outreach(db,contact)]


@router.post("/contacts/{cid}/drafts",status_code=201)
def save_outreach(tracker: Pipeline,store: Store,cid: int,request: SavedOutreach):
    with tracker.engine.connect() as db:
        before = source_version(item(db,cid)["payload"])
    generated = outreach_draft(tracker,store,cid,request)
    with tracker.write() as db:
        contact = item(db,cid)
        source = source_version(contact["payload"])
        if source != before:
            raise CandidateError("contact_evidence_changed",409)
        if request.application_id and request.application_id not in contact["payload"].get("application_ids",[]):
            raise CandidateError("outreach_application_not_linked",409)
        previous = saved_outreach(db,contact)
        payload = request.model_dump() | {"contact_id":cid,"source_version":source,
            "version":previous[0]["payload"]["version"]+1 if previous else 1,
            "generated_text":generated["text"],"candidate_evidence":generated["qualification_evidence"],
            "warnings":["Employer affiliation does not establish responsibility for the vacancy.",
                        "Edited text is user-authored and should be reviewed before use."]}
        return {"id":add(db,"outreach_draft",contact["company_id"],contact["job_id"],payload),"version":payload["version"]}
