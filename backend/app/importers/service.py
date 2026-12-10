"""Service layer for smart job source preview, watchlist, discovery, matching, and Tracker handoff."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, delete, desc, insert, select, update

from ..candidate_store import CandidateError, CandidateStore
from ..discovery_policy import require_job_persistence
from ..job_normalization import canonical_application, clean, folded, now_utc
from ..matching.domain import SkillLexicon, digest, load_rules
from ..matching.engine import assess
from ..matching.evidence import load_evidence
from ..schema_v1 import companies, jobs
from ..schema_v5 import applications
from ..schema_v8 import company_watchlist, import_discovery_runs, source_imports
from ..tracker_models import Create as TrackerCreate
from ..tracker_store import Tracker
from ..web_urls import parse_web_url
from .ats_discovery import (
    DiscoveredVacancy,
    fetch_ashby,
    fetch_greenhouse,
    fetch_lever,
    inspect_career_portal,
    search_freehire_company,
)
from .base import ImportPreview, ParsedSourceRow, SourceParser
from .outbound import OutboundBlockedError, SafeHttpClient
from .spreadsheet import SpreadsheetParser, detect_ats


class CommitImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    file_hash: str = Field(min_length=16, max_length=128)
    format: Literal["xlsx", "csv"]
    rows: list[ParsedSourceRow] = Field(min_length=1, max_length=2000)


class WatchlistUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_name: str | None = Field(default=None, min_length=1, max_length=200)
    company_type: str | None = Field(default=None, max_length=120)
    locations: list[str] | None = None
    notes: str | None = Field(default=None, max_length=2000)
    careers_url: str | None = Field(default=None, max_length=1000)
    direct_job_url: str | None = Field(default=None, max_length=1000)
    active: bool | None = None


class DiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    watchlist_ids: list[int] = Field(default_factory=list, max_length=100)
    include_freehire: bool = False
    max_per_company: int = Field(default=15, ge=1, le=50)


class TrackDiscoveredRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_name: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    description: str = Field(default="", max_length=20000)
    application_url: str | None = Field(default=None, max_length=1000)
    source_url: str | None = Field(default=None, max_length=1000)
    source_kind: str = Field(default="career_portal", max_length=60)
    vacancy_status: str = Field(default="unverified", max_length=40)
    employment_type: str | None = Field(default=None, max_length=60)
    work_mode: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=2000)


def _norm_company(name: str) -> str:
    return folded(clean(name) or "")


def _validate_optional_url(raw: str | None, field: str) -> str | None:
    cleaned = clean(raw)
    if not cleaned:
        return None
    try:
        return str(parse_web_url(cleaned))
    except ValueError:
        raise CandidateError(f"invalid_{field}", 422) from None


class SourceImporterService:
    def __init__(self, engine: Engine, candidate: CandidateStore, parsers: list[SourceParser] | None = None) -> None:
        self.engine = engine
        self.candidate = candidate
        self.parsers: list[SourceParser] = parsers or [SpreadsheetParser()]

    def preview_upload(self, filename: str, content: bytes) -> ImportPreview:
        parser = next((p for p in self.parsers if p.can_parse(filename, content)), None)
        if parser is None:
            raise CandidateError("unsupported_source_format", 422)
        preview = parser.parse(filename, content)
        with self.engine.connect() as db:
            existing = {
                row["normalized_name"]: row["id"]
                for row in db.execute(select(company_watchlist.c.id, company_watchlist.c.normalized_name)).mappings()
            }
        for row in preview.rows:
            norm = _norm_company(row.company_name)
            if norm and norm in existing:
                row.duplicate = True
                row.existing_watchlist_id = existing[norm]
        return preview

    def commit_import(self, request: CommitImportRequest) -> dict[str, Any]:
        now = now_utc()
        active_rows = [row for row in request.rows if not row.excluded]
        if not active_rows:
            raise CandidateError("no_rows_selected", 422)

        validated: list[dict[str, Any]] = []
        for row in active_rows:
            name = clean(row.company_name)
            if not name:
                raise CandidateError("company_name_required", 422)
            careers_url = _validate_optional_url(row.careers_url, "careers_url")
            direct_job_url = _validate_optional_url(row.direct_job_url, "direct_job_url")
            ats_provider, ats_token = detect_ats(careers_url or direct_job_url)
            validated.append(
                {
                    "company_name": name,
                    "normalized_name": _norm_company(name),
                    "company_type": clean(row.company_type),
                    "locations": [clean(loc) for loc in row.locations if clean(loc)],
                    "notes": clean(row.notes),
                    "careers_url": careers_url,
                    "direct_job_url": direct_job_url,
                    "ats_provider": ats_provider,
                    "ats_board_token": ats_token,
                    "recruiter_info": row.recruiter_info or {},
                    "provenance_entry": {
                        "file_hash": request.file_hash,
                        "filename": request.filename,
                        "imported_at": now,
                        **row.provenance,
                    },
                }
            )

        inserted = 0
        updated = 0
        with self.engine.begin() as db:
            db.exec_driver_sql("BEGIN IMMEDIATE")
            import_res = db.execute(
                insert(source_imports).values(
                    filename=request.filename,
                    file_hash=request.file_hash,
                    format=request.format,
                    status="completed",
                    row_count=len(validated),
                    created_at=now,
                    summary={"inserted": 0, "updated": 0},
                )
            )
            import_id = int(import_res.inserted_primary_key[0])

            for item in validated:
                existing = db.execute(
                    select(company_watchlist).where(company_watchlist.c.normalized_name == item["normalized_name"])
                ).mappings().one_or_none()
                if existing is None:
                    db.execute(
                        insert(company_watchlist).values(
                            import_id=import_id,
                            company_name=item["company_name"],
                            normalized_name=item["normalized_name"],
                            company_type=item["company_type"],
                            locations=item["locations"],
                            notes=item["notes"],
                            careers_url=item["careers_url"],
                            direct_job_url=item["direct_job_url"],
                            ats_provider=item["ats_provider"],
                            ats_board_token=item["ats_board_token"],
                            recruiter_info=item["recruiter_info"],
                            provenance={"imports": [item["provenance_entry"]]},
                            active=True,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    inserted += 1
                else:
                    prior_prov = dict(existing["provenance"] or {})
                    imports_list = list(prior_prov.get("imports") or [])
                    entry_key = (item["provenance_entry"].get("file_hash"), item["provenance_entry"].get("source_row"))
                    if not any((p.get("file_hash"), p.get("source_row")) == entry_key for p in imports_list):
                        imports_list.append(item["provenance_entry"])
                    prior_prov["imports"] = imports_list

                    merged_locs = list(dict.fromkeys([*(existing["locations"] or []), *item["locations"]]))
                    merged_recruiter = {**item["recruiter_info"], **(existing["recruiter_info"] or {})}
                    db.execute(
                        update(company_watchlist)
                        .where(company_watchlist.c.id == existing["id"])
                        .values(
                            company_type=existing["company_type"] or item["company_type"],
                            locations=merged_locs,
                            notes=existing["notes"] or item["notes"],
                            careers_url=existing["careers_url"] or item["careers_url"],
                            direct_job_url=existing["direct_job_url"] or item["direct_job_url"],
                            ats_provider=existing["ats_provider"] or item["ats_provider"],
                            ats_board_token=existing["ats_board_token"] or item["ats_board_token"],
                            recruiter_info=merged_recruiter,
                            provenance=prior_prov,
                            updated_at=now,
                        )
                    )
                    updated += 1

            db.execute(
                update(source_imports)
                .where(source_imports.c.id == import_id)
                .values(summary={"inserted": inserted, "updated": updated})
            )
        return {"import_id": import_id, "inserted": inserted, "updated": updated, "total": len(validated)}

    def list_history(self, limit: int = 25) -> list[dict[str, Any]]:
        with self.engine.connect() as db:
            rows = db.execute(select(source_imports).order_by(desc(source_imports.c.id)).limit(limit)).mappings().all()
            return [dict(r) for r in rows]

    def list_watchlist(self) -> list[dict[str, Any]]:
        with self.engine.connect() as db:
            rows = db.execute(select(company_watchlist).order_by(company_watchlist.c.company_name)).mappings().all()
            return [dict(r) for r in rows]

    def update_watchlist(self, watchlist_id: int, patch: WatchlistUpdate) -> dict[str, Any]:
        values: dict[str, Any] = {"updated_at": now_utc()}
        if patch.company_name is not None:
            name = clean(patch.company_name)
            if not name:
                raise CandidateError("company_name_required", 422)
            values["company_name"] = name
            values["normalized_name"] = _norm_company(name)
        if patch.company_type is not None:
            values["company_type"] = clean(patch.company_type)
        if patch.locations is not None:
            values["locations"] = [clean(loc) for loc in patch.locations if clean(loc)]
        if patch.notes is not None:
            values["notes"] = clean(patch.notes)
        if patch.careers_url is not None:
            values["careers_url"] = _validate_optional_url(patch.careers_url, "careers_url")
        if patch.direct_job_url is not None:
            values["direct_job_url"] = _validate_optional_url(patch.direct_job_url, "direct_job_url")
        if "careers_url" in values or "direct_job_url" in values:
            with self.engine.connect() as db:
                cur = db.execute(select(company_watchlist).where(company_watchlist.c.id == watchlist_id)).mappings().one_or_none()
            if cur is None:
                raise CandidateError("watchlist_not_found", 404)
            target_url = values.get("careers_url", cur["careers_url"]) or values.get("direct_job_url", cur["direct_job_url"])
            ats_p, ats_t = detect_ats(target_url)
            values["ats_provider"] = ats_p
            values["ats_board_token"] = ats_t
        if patch.active is not None:
            values["active"] = patch.active

        with self.engine.begin() as db:
            res = db.execute(update(company_watchlist).where(company_watchlist.c.id == watchlist_id).values(**values))
            if res.rowcount == 0:
                raise CandidateError("watchlist_not_found", 404)
            row = db.execute(select(company_watchlist).where(company_watchlist.c.id == watchlist_id)).mappings().one()
            return dict(row)

    def delete_watchlist(self, watchlist_id: int) -> dict[str, bool]:
        with self.engine.begin() as db:
            res = db.execute(delete(company_watchlist).where(company_watchlist.c.id == watchlist_id))
            if res.rowcount == 0:
                raise CandidateError("watchlist_not_found", 404)
        return {"deleted": True}

    def create_discovery_run(self, request: DiscoveryRequest) -> tuple[int, list[dict[str, Any]]]:
        with self.engine.connect() as db:
            query = select(company_watchlist).where(company_watchlist.c.active.is_(True))
            if request.watchlist_ids:
                query = select(company_watchlist).where(company_watchlist.c.id.in_(request.watchlist_ids))
            targets = [dict(r) for r in db.execute(query.order_by(company_watchlist.c.id)).mappings()]
        if not targets:
            raise CandidateError("no_watchlist_targets", 422)

        now = now_utc()
        progress = {"total": len(targets), "completed": 0, "failed": 0, "current_company": None}
        with self.engine.begin() as db:
            res = db.execute(
                insert(import_discovery_runs).values(
                    watchlist_ids=[t["id"] for t in targets],
                    status="running",
                    progress=progress,
                    results={"vacancies": [], "company_statuses": []},
                    started_at=now,
                )
            )
            run_id = int(res.inserted_primary_key[0])
        return run_id, targets

    async def execute_discovery_run(
        self,
        run_id: int,
        targets: list[dict[str, Any]],
        request: DiscoveryRequest,
        *,
        http_client: SafeHttpClient | None = None,
    ) -> dict[str, Any]:
        client = http_client or SafeHttpClient()
        rules = load_rules()
        lexicon = SkillLexicon(rules)
        evidence = load_evidence(self.candidate, lexicon)
        now_dt = datetime.now(timezone.utc)

        with self.engine.connect() as db:
            existing_jobs = [
                {
                    "id": row["id"],
                    "company": folded(row["company"]),
                    "title": folded(row["title"]),
                    "canonical_application_url": row["canonical_application_url"],
                }
                for row in db.execute(
                    select(jobs.c.id, jobs.c.title, jobs.c.canonical_application_url, companies.c.name.label("company"))
                    .select_from(jobs.outerjoin(companies, jobs.c.company_id == companies.c.id))
                ).mappings()
            ]
            tracked_job_ids = {
                row[0] for row in db.execute(select(applications.c.job_id).where(applications.c.job_id.is_not(None))).all()
            }

        vacancies_out: list[dict[str, Any]] = []
        company_statuses: list[dict[str, Any]] = []
        completed = 0
        failed = 0

        async def _discover_company(target: dict[str, Any]) -> tuple[list[DiscoveredVacancy], dict[str, Any]]:
            found: list[DiscoveredVacancy] = []
            notes: list[str] = []
            status = "completed"
            ats_p = target.get("ats_provider")
            ats_tok = target.get("ats_board_token")
            careers_url = target.get("careers_url")
            cname = target["company_name"]
            wid = target["id"]

            try:
                if ats_p == "greenhouse" and ats_tok:
                    found.extend(await fetch_greenhouse(client, cname, wid, ats_tok, limit=request.max_per_company))
                elif ats_p == "lever" and ats_tok:
                    found.extend(await fetch_lever(client, cname, wid, ats_tok, limit=request.max_per_company))
                elif ats_p == "ashby" and ats_tok:
                    found.extend(await fetch_ashby(client, cname, wid, ats_tok, limit=request.max_per_company))
                elif careers_url:
                    portal_jobs, portal_notes = await inspect_career_portal(
                        client, cname, wid, careers_url, limit=request.max_per_company
                    )
                    found.extend(portal_jobs)
                    notes.extend(portal_notes)
                    if not portal_jobs and any("blocked or unavailable" in n for n in portal_notes):
                        status = "failed"
                else:
                    notes.append("No careers URL or ATS board configured.")

                if request.include_freehire:
                    found.extend(await search_freehire_company(cname, wid, limit=min(10, request.max_per_company)))
            except (OutboundBlockedError, ValueError, OSError) as exc:
                status = "failed"
                notes.append(str(exc))
            except Exception as exc:
                status = "failed"
                notes.append(f"Unexpected error: {type(exc).__name__}")

            return found, {
                "watchlist_id": wid,
                "company_name": cname,
                "status": status,
                "found_count": len(found),
                "notes": notes,
            }

        try:
            tasks = [_discover_company(t) for t in targets]
            for coro in asyncio.as_completed(tasks):
                found, cstatus = await coro
                company_statuses.append(cstatus)
                if cstatus["status"] == "failed":
                    failed += 1
                else:
                    completed += 1

                for vac in found:
                    job_dict = {
                        "id": 0,
                        "title": vac.title,
                        "company": vac.company_name,
                        "description": vac.description,
                        "original_location": vac.location,
                        "employment_type": vac.employment_type,
                        "work_mode": vac.work_mode,
                        "application_url": vac.application_url,
                        "vacancy_status": "open" if vac.vacancy_status == "verified_active" else "unknown",
                        "vacancy_verified_at": now_utc() if vac.vacancy_status == "verified_active" else None,
                    }
                    assessment = assess(job_dict, evidence, rules, lexicon, now_dt)
                    canon_url = canonical_application(vac.application_url or vac.source_url)
                    dup_job_id = None
                    for ej in existing_jobs:
                        if (canon_url and ej["canonical_application_url"] == canon_url) or (
                            ej["company"] == folded(vac.company_name) and ej["title"] == folded(vac.title)
                        ):
                            dup_job_id = ej["id"]
                            break

                    vacancies_out.append(
                        {
                            "id": digest([vac.company_name, vac.title, vac.application_url or vac.source_url or vac.source_kind]),
                            "watchlist_id": vac.watchlist_id,
                            "company_name": vac.company_name,
                            "title": vac.title,
                            "location": vac.location,
                            "description": vac.description[:2000],
                            "application_url": vac.application_url,
                            "source_url": vac.source_url,
                            "source_kind": vac.source_kind,
                            "vacancy_status": vac.vacancy_status,
                            "evidence": vac.evidence,
                            "posted_at": vac.posted_at,
                            "employment_type": vac.employment_type,
                            "work_mode": vac.work_mode,
                            "eligibility": assessment["eligibility"],
                            "disposition": assessment["disposition"],
                            "score": assessment["score"]["score"],
                            "band": assessment["score"]["band"],
                            "hard_failures": assessment["hard_failures"],
                            "uncertain_requirements": assessment["uncertain_requirements"],
                            "duplicate_of_job_id": dup_job_id,
                            "already_tracked": bool(dup_job_id and dup_job_id in tracked_job_ids),
                        }
                    )

                with self.engine.begin() as db:
                    db.execute(
                        update(import_discovery_runs)
                        .where(import_discovery_runs.c.id == run_id)
                        .values(
                            progress={
                                "total": len(targets),
                                "completed": completed,
                                "failed": failed,
                                "current_company": cstatus["company_name"],
                            }
                        )
                    )

            disp_rank = {"PRIORITIZE": 0, "REVIEW": 1, "SKIP": 2}
            vac_rank = {"verified_active": 0, "unverified": 1, "unknown": 2, "inaccessible": 3, "closed": 4}
            vacancies_out.sort(
                key=lambda v: (
                    disp_rank.get(v["disposition"], 9),
                    vac_rank.get(v["vacancy_status"], 9),
                    -(v["score"] or 0.0),
                    v["company_name"],
                )
            )
            final_status = "failed" if completed == 0 and failed > 0 else ("partial_failure" if failed > 0 else "completed")
            results_payload = {"vacancies": vacancies_out, "company_statuses": company_statuses}
            with self.engine.begin() as db:
                db.execute(
                    update(import_discovery_runs)
                    .where(import_discovery_runs.c.id == run_id)
                    .values(
                        status=final_status,
                        ended_at=now_utc(),
                        results=results_payload,
                        progress={"total": len(targets), "completed": completed, "failed": failed, "current_company": None},
                    )
                )
                for cstatus in company_statuses:
                    if cstatus["status"] != "failed":
                        db.execute(
                            update(company_watchlist)
                            .where(company_watchlist.c.id == cstatus["watchlist_id"])
                            .values(last_checked_at=now_utc())
                        )
            return self.get_run(run_id)
        except Exception as exc:
            with self.engine.begin() as db:
                db.execute(
                    update(import_discovery_runs)
                    .where(import_discovery_runs.c.id == run_id)
                    .values(status="failed", ended_at=now_utc(), error_summary=f"{type(exc).__name__}: {exc}")
                )
            raise

    def get_run(self, run_id: int) -> dict[str, Any]:
        with self.engine.connect() as db:
            row = db.execute(select(import_discovery_runs).where(import_discovery_runs.c.id == run_id)).mappings().one_or_none()
            if row is None:
                raise CandidateError("discovery_run_not_found", 404)
            return dict(row)

    def save_to_tracker(self, request: TrackDiscoveredRequest) -> dict[str, Any]:
        payload = request.model_dump()
        require_job_persistence(payload)
        app_url = _validate_optional_url(request.application_url, "application_url")
        src_url = _validate_optional_url(request.source_url, "source_url")
        canon = canonical_application(app_url or src_url)
        now = now_utc()
        norm_co = _norm_company(request.company_name)

        with self.engine.begin() as db:
            db.exec_driver_sql("BEGIN IMMEDIATE")
            co_id = db.scalar(select(companies.c.id).where(companies.c.normalized_name == norm_co))
            if co_id is None:
                co_res = db.execute(
                    insert(companies).values(
                        identity=f"company:{norm_co}",
                        name=clean(request.company_name),
                        normalized_name=norm_co,
                        created_at=now,
                        updated_at=now,
                    )
                )
                co_id = int(co_res.inserted_primary_key[0])

            job_id = None
            if canon:
                job_id = db.scalar(select(jobs.c.id).where(jobs.c.canonical_application_url == canon))
            if job_id is None:
                job_id = db.scalar(
                    select(jobs.c.id).where(
                        jobs.c.company_id == co_id,
                        jobs.c.normalized_title == folded(request.title),
                    )
                )
            if job_id is None:
                source_key = digest([request.source_kind, request.company_name, request.title, canon or ""])
                job_res = db.execute(
                    insert(jobs).values(
                        provider=request.source_kind,
                        freehire_slug=f"source-{source_key[:24]}",
                        company_id=co_id,
                        title=clean(request.title),
                        normalized_title=folded(request.title),
                        description=request.description or None,
                        original_location=clean(request.location),
                        work_mode=request.work_mode,
                        employment_type=request.employment_type,
                        application_url=app_url,
                        canonical_application_url=canon,
                        catalog_source=request.source_kind,
                        integration_source="source_importer",
                        vacancy_status="open" if request.vacancy_status == "verified_active" else "unknown",
                        vacancy_verified_at=now if request.vacancy_status == "verified_active" else None,
                        first_seen_at=now,
                        last_seen_at=now,
                        discovered_at=now,
                        updated_at=now,
                    )
                )
                job_id = int(job_res.inserted_primary_key[0])

        tracker = Tracker(self.engine)
        created = tracker.create(
            TrackerCreate(
                job_id=job_id,
                company=clean(request.company_name),
                title=clean(request.title),
                location=clean(request.location),
                application_url=app_url or src_url,
                source=request.source_kind,
                notes=clean(request.notes),
                status="SHORTLISTED",
            )
        )
        return {"job_id": job_id, "application": created}
