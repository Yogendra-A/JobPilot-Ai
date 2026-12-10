"""SQLite persistence and query operations for the job catalog."""
from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, and_, case, delete, func, insert, literal, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection

from .discovery_policy import require_job_persistence
from .job_normalization import folded, location_parts, now_utc, timestamp
from .schema_v1 import companies, discoveries, duplicate_candidates, jobs, search_runs

PROVIDER = "freehire"
SOURCE = "freehire_mcp"


class JobRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def start_run(self, configuration: dict[str, Any], status: str = "running") -> int:
        with self.engine.begin() as connection:
            # A caller must own the workspace lock before creating a run.
            connection.execute(update(search_runs).where(search_runs.c.status.in_(("queued", "running"))).values(
                status="interrupted", completed_at=now_utc(), error_summary="Previous worker stopped before completion.",
            ))
            result = connection.execute(insert(search_runs).values(
                started_at=now_utc(), integration_source=SOURCE, configuration=configuration, status=status,
            ).returning(search_runs.c.id))
            return result.scalar_one()

    def update_run(self, run_id: int, **values: Any) -> None:
        with self.engine.begin() as connection:
            connection.execute(update(search_runs).where(search_runs.c.id == run_id).values(**values))

    def existing(self, slugs: list[str]) -> dict[str, dict[str, Any]]:
        found = {}
        with self.engine.connect() as connection:
            for offset in range(0, len(slugs), 500):
                rows = connection.execute(select(
                    jobs.c.id, jobs.c.freehire_slug, jobs.c.details_fetched_at, jobs.c.posted_at, jobs.c.description,
                ).where(jobs.c.provider == PROVIDER, jobs.c.freehire_slug.in_(slugs[offset:offset + 500]))).mappings()
                found.update((row["freehire_slug"], dict(row)) for row in rows)
        return found

    @staticmethod
    def _company(connection: Connection, name: str | None, slug: str | None, now: str) -> int | None:
        normalized = folded(name)
        existing = None
        if slug:
            existing = connection.execute(select(companies).where(companies.c.freehire_slug == slug)).mappings().first()
        if not existing and normalized:
            candidates = connection.execute(select(companies).where(
                companies.c.normalized_name == normalized,
            ).limit(2)).mappings().all()
            if len(candidates) == 1 and (slug is None or candidates[0]["freehire_slug"] is None):
                existing = candidates[0]
        if existing:
            values = {}
            if name and (slug or not existing["freehire_slug"]):
                values.update(name=name, normalized_name=normalized)
            if slug and not existing["freehire_slug"]:
                values.update(freehire_slug=slug, identity=f"slug:{slug}")
            if any(existing[key] != value for key, value in values.items()):
                connection.execute(update(companies).where(companies.c.id == existing["id"]).values(**values, updated_at=now))
            return existing["id"]
        if not normalized:
            return None
        identity = f"slug:{slug}" if slug else f"name:{normalized}"
        statement = sqlite_insert(companies).values(
            identity=identity, name=name, freehire_slug=slug, normalized_name=normalized, created_at=now, updated_at=now,
        ).on_conflict_do_nothing(index_elements=[companies.c.identity])
        connection.execute(statement)
        return connection.execute(select(companies.c.id).where(companies.c.identity == identity)).scalar_one()

    @staticmethod
    def _flag_duplicates(connection: Connection, job_id: int, company_id: int | None, now: str) -> None:
        current = connection.execute(select(jobs).where(jobs.c.id == job_id)).mappings().one()
        identity = current["canonical_application_url"]
        fingerprint = current["content_fingerprint"]
        signals = []
        if identity:
            signals.append(jobs.c.canonical_application_url == identity)
        if fingerprint and company_id and current["normalized_title"] and current["normalized_location"]:
            company_name = select(companies.c.normalized_name).where(companies.c.id == company_id).scalar_subquery()
            signals.append(and_(
                jobs.c.content_fingerprint == fingerprint, jobs.c.normalized_title == current["normalized_title"],
                jobs.c.normalized_location == current["normalized_location"],
                jobs.c.company_id.in_(select(companies.c.id).where(companies.c.normalized_name == company_name)),
            ))
        pair = or_(duplicate_candidates.c.job_id == job_id, duplicate_candidates.c.other_job_id == job_id)
        old_matches = {
            (row["job_id"], row["other_job_id"]): row["reason"]
            for row in connection.execute(select(duplicate_candidates).where(pair)).mappings()
        }
        if signals:
            candidates = connection.execute(select(
                jobs.c.id, jobs.c.canonical_application_url,
            ).where(jobs.c.id != job_id, or_(*signals))).mappings()
            for candidate in candidates:
                left, right = sorted((job_id, candidate["id"]))
                reason = "application_url" if identity and identity == candidate["canonical_application_url"] else "company_title_location_description"
                if old_matches.pop((left, right), None) == reason:
                    continue
                connection.execute(sqlite_insert(duplicate_candidates).values(
                    job_id=left, other_job_id=right, reason=reason, flagged_at=now,
                ).on_conflict_do_update(
                    index_elements=[duplicate_candidates.c.job_id, duplicate_candidates.c.other_job_id],
                    set_={"reason": reason},
                ))
        for left, right in old_matches:
            connection.execute(delete(duplicate_candidates).where(
                duplicate_candidates.c.job_id == left, duplicate_candidates.c.other_job_id == right,
            ))

    def save_discovery(
        self, run_id: int, slug: str, normalized: dict[str, Any], query_indexes: list[int], *, detail: bool,
    ) -> tuple[int, bool]:
        require_job_persistence(normalized, {"slug": slug})
        now = now_utc()
        values = {key: value for key, value in normalized.items() if key in jobs.c and value is not None}
        if detail:
            values["details_fetched_at"] = now
            for key in ("reality", "fake_freshness", "ghost_level", "ghost_criteria"):
                values[key] = normalized[key]
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            previous = connection.execute(select(jobs.c.id, jobs.c.company_id).where(
                jobs.c.provider == PROVIDER, jobs.c.freehire_slug == slug,
            )).mappings().one_or_none()
            company_id = self._company(connection, normalized["company_name"], normalized["company_slug"], now)
            if company_id is not None:
                values["company_id"] = company_id
            if normalized["closed_at"]:
                values["vacancy_status"] = "closed"
            if previous:
                job_id = previous["id"]
                connection.execute(update(jobs).where(jobs.c.id == job_id).values(**values, updated_at=now))
            else:
                job_id = connection.execute(insert(jobs).values(
                    provider=PROVIDER, freehire_slug=slug, integration_source=SOURCE, discovered_at=now, updated_at=now, **values,
                ).returning(jobs.c.id)).scalar_one()
            connection.execute(sqlite_insert(discoveries).values(
                job_id=job_id, run_id=run_id, discovered_at=now, query_indexes=query_indexes,
            ).on_conflict_do_nothing())
            self._flag_duplicates(connection, job_id, company_id or (previous["company_id"] if previous else None), now)
        return job_id, previous is None

    def update_vacancies(self, rows: list[dict[str, Any]], allowed: set[str]) -> set[str]:
        verified = set()
        now = now_utc()
        with self.engine.begin() as connection:
            for row in rows:
                if not isinstance(row, dict):
                    continue
                slug = row.get("slug")
                status = row.get("status")
                if not isinstance(slug, str) or slug not in allowed or status not in ("open", "closed", "not_found"):
                    continue
                values = {"vacancy_status": status, "vacancy_verified_at": now, "updated_at": now}
                if status == "open":
                    values["closed_at"] = None
                elif closed := timestamp(row.get("closed_at")):
                    values["closed_at"] = closed
                if last_seen := timestamp(row.get("last_seen_at")):
                    values["last_seen_at"] = last_seen
                result = connection.execute(update(jobs).where(
                    jobs.c.provider == PROVIDER, jobs.c.freehire_slug == slug,
                ).values(**values))
                if result.rowcount:
                    verified.add(slug)
        return verified

    def vacancy_targets(self, limit: int) -> list[str]:
        with self.engine.connect() as connection:
            return list(connection.scalars(select(jobs.c.freehire_slug).where(jobs.c.provider == PROVIDER).order_by(
                jobs.c.vacancy_verified_at.asc().nulls_first(), jobs.c.id,
            ).limit(limit)))

    def stats(self) -> dict[str, Any]:
        with self.engine.connect() as connection:
            result = {
                table.name: connection.scalar(select(func.count()).select_from(table))
                for table in (jobs, companies, search_runs, discoveries, duplicate_candidates)
            }
            result["with_descriptions"] = connection.scalar(select(func.count()).select_from(jobs).where(jobs.c.description.is_not(None)))
            result["vacancy_status"] = {
                status or "unknown": count for status, count in connection.execute(
                    select(jobs.c.vacancy_status, func.count()).group_by(jobs.c.vacancy_status),
                )
            }
            return result

    def job_list(self, *, limit: int, offset: int, sort: str = "discovered",
                 job_ids: list[int] | None = None, scores: dict[int, float] | None = None,
                 run_id: int | None = None, **filters: Any) -> dict[str, Any]:
        base = jobs.outerjoin(companies, jobs.c.company_id == companies.c.id)
        columns = [column for column in jobs.c if column.name not in {
            "description", "content_fingerprint", "canonical_application_url",
        }]
        clauses = []
        if job_ids is not None:
            clauses.append(jobs.c.id.in_(job_ids))
        if run_id is not None:
            clauses.append(jobs.c.id.in_(select(discoveries.c.job_id).where(discoveries.c.run_id == run_id)))
        for key, value in filters.items():
            if value is None:
                continue
            if key == "posted_since":
                clauses.append(jobs.c.posted_at >= timestamp(value))
            elif key == "posted_before":
                clauses.append(jobs.c.posted_at < timestamp(value))
            elif key == "company":
                clauses.append(companies.c.normalized_name.contains(folded(value) or "", autoescape=True))
            elif key == "title":
                clauses.append(jobs.c.normalized_title.contains(folded(value) or "", autoescape=True))
            elif key == "location":
                _, _, normalized = location_parts(value)
                clauses.append(jobs.c.normalized_location.contains(normalized or "", autoescape=True))
            else:
                clauses.append(jobs.c[key] == (folded(value) if isinstance(value, str) else value))
        statement = select(*columns, companies.c.name.label("company")).select_from(base).where(*clauses)
        scores_expr = case(scores, value=jobs.c.id) if scores else literal(None)
        ordering = {"discovered": jobs.c.discovered_at.desc(), "posted": jobs.c.posted_at.desc(),
                    "score": scores_expr.desc().nulls_last(), "company": companies.c.normalized_name.asc().nulls_last(),
                    "title": jobs.c.normalized_title.asc().nulls_last()}[sort]
        return self._page(statement, ordering, jobs.c.id.desc(), limit=limit, offset=offset)

    def company_list(self, limit: int, offset: int) -> dict[str, Any]:
        columns = [column for column in companies.c if column.name != "identity"]
        return self._page(select(*columns), companies.c.normalized_name, companies.c.id, limit=limit, offset=offset)

    def run_list(self, limit: int, offset: int) -> dict[str, Any]:
        return self._page(select(search_runs), search_runs.c.id.desc(), limit=limit, offset=offset)

    def _page(self, statement, *ordering, limit: int, offset: int) -> dict[str, Any]:
        with self.engine.connect() as connection:
            connection.exec_driver_sql("BEGIN")
            total = connection.scalar(select(func.count()).select_from(statement.subquery()))
            rows = connection.execute(statement.order_by(*ordering).limit(limit).offset(offset)).mappings().all()
        return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset}

    def job(self, job_id: int) -> dict[str, Any] | None:
        columns = [column for column in jobs.c if column.name not in {"content_fingerprint", "canonical_application_url"}]
        with self.engine.connect() as connection:
            row = connection.execute(select(*columns, companies.c.name.label("company")).select_from(
                jobs.outerjoin(companies, jobs.c.company_id == companies.c.id),
            ).where(jobs.c.id == job_id)).mappings().one_or_none()
            if row is None:
                return None
            result = dict(row)
            result["discovery_run_ids"] = list(connection.scalars(
                select(discoveries.c.run_id).where(discoveries.c.job_id == job_id).order_by(discoveries.c.run_id),
            ))
            result["duplicate_candidates"] = [dict(item) for item in connection.execute(select(duplicate_candidates).where(
                or_(duplicate_candidates.c.job_id == job_id, duplicate_candidates.c.other_job_id == job_id),
            )).mappings()]
            return result

    def run(self, run_id: int) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(select(search_runs).where(search_runs.c.id == run_id)).mappings().one_or_none()
            return dict(row) if row else None
