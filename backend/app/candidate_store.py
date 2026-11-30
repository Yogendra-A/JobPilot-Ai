"""Private candidate and resume persistence shared by the CLI and API."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unicodedata
from collections import defaultdict
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Engine, delete, func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .candidate_models import DEFAULT_ROLES, Preferences, Profile, ResumeMetadata, ResumePatch
from .config import PROJECT_ROOT
from .job_normalization import folded, now_utc
from .resume_parser import MAX_BYTES
from .schema_v2 import candidate_profiles, resume_blobs, resume_evidence, resumes
from .search_preferences import SearchPreferences
from .skills import normalized_skill, skill_aliases

WORKERS = threading.BoundedSemaphore(2)
PREFERENCES_PATH = PROJECT_ROOT / "config" / "search_preferences.json"


class CandidateError(Exception):
    def __init__(self, code: str, status: int = 422, *, resume_id: int | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.resume_id = resume_id


def safe_filename(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).strip()
    if not value or len(value) > 200 or any(char in value for char in '/\\:<>|?*"') or any(
        unicodedata.category(char).startswith("C") for char in value
    ) or not value.casefold().endswith(".pdf") or not value[:-4].strip(" ."):
        raise CandidateError("invalid_pdf_filename")
    stem = value.split(".", 1)[0].strip().upper()
    if stem in {"CON", "PRN", "AUX", "NUL"} or re.fullmatch(r"(?:COM|LPT)[1-9]", stem):
        raise CandidateError("invalid_pdf_filename")
    return value


def run_pdf_worker(data: bytes, *, validate: bool = False) -> dict:
    if len(data) > MAX_BYTES:
        raise CandidateError("file_too_large", 413)
    if not WORKERS.acquire(timeout=5):
        raise CandidateError("parser_busy", 503)
    try:
        args = [sys.executable, "-m", "backend.app.resume_parser"]
        if validate:
            args.append("--validate")
        process = subprocess.run(
            args, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=PROJECT_ROOT,
            timeout=20, check=True, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        result = json.loads(process.stdout)
        if error := result.get("error"):
            raise CandidateError(error)
        return result
    except subprocess.TimeoutExpired:
        raise CandidateError("parser_timeout", 422) from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise CandidateError("parser_unavailable", 503) from None
    finally:
        WORKERS.release()


def _seed(connection) -> None:
    now = now_utc()
    connection.execute(sqlite_insert(candidate_profiles).values(
        id=1, profile=Profile().model_dump(mode="json"), preferences={}, field_provenance={},
        created_at=now, updated_at=now,
    ).on_conflict_do_nothing())


def stored_search_preferences(engine: Engine) -> dict:
    with engine.connect() as connection:
        data = connection.scalar(select(candidate_profiles.c.preferences).where(candidate_profiles.c.id == 1)) or {}
    return _shared_preferences(data)


def _shared_preferences(data: dict) -> dict:
    return {
        target: data[source] for source, target in (
            ("target_roles", "roles"), ("preferred_locations", "locations"), ("employment_types", "employment_types"),
            ("work_modes", "work_modes"),
        ) if data.get(source) is not None
    }


class CandidateStore:
    def __init__(self, engine: Engine, root: Path, temp: Path) -> None:
        self.engine = engine
        self.root = root.resolve()
        self.temp = temp.resolve()
        if not self.root.is_relative_to(PROJECT_ROOT) or not self.temp.is_relative_to(PROJECT_ROOT):
            raise CandidateError("unsafe_storage_path", 500)

    def _path(self, key: str) -> Path:
        if not re.fullmatch(r"(?:files/[0-9a-f]{64}\.pdf|parsed/\d+-[0-9a-f]{32}\.json)", key):
            raise CandidateError("invalid_storage_reference", 500)
        target = self.root / key
        if target.resolve() != target or not target.is_relative_to(self.root):
            raise CandidateError("unsafe_storage_path", 500)
        return target

    def _write(self, target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.temp.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.temp, delete=False) as output:
                tmp = Path(output.name)
                output.write(data)
            tmp.replace(target)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    @staticmethod
    def _resume(connection, resume_id: int):
        row = connection.execute(select(resumes, resume_blobs.c.size_bytes, resume_blobs.c.storage_key).join(
            resume_blobs, resumes.c.sha256 == resume_blobs.c.sha256,
        ).where(resumes.c.id == resume_id)).mappings().one_or_none()
        if row is None:
            raise CandidateError("resume_not_found", 404)
        return row

    @staticmethod
    def _public(row) -> dict:
        result = {key: value for key, value in row.items() if key not in {"storage_key", "artifact_key", "candidate_id"}}
        result["version"] = row["id"]
        return result

    def upload(self, data: bytes, filename: str, metadata: ResumeMetadata, *, reuse: bool = False) -> dict:
        filename = safe_filename(filename)
        result = run_pdf_worker(data, validate=True)
        digest = hashlib.sha256(data).hexdigest()
        key = f"files/{digest}.pdf"
        target = self._path(key)
        values = metadata.model_dump()
        if values["target_roles"] is None:
            values["target_roles"] = DEFAULT_ROLES.get(metadata.resume_type, [])
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            previous = connection.scalar(select(resumes.c.id).where(resumes.c.sha256 == digest).order_by(resumes.c.id))
            if previous is not None and not reuse:
                raise CandidateError("duplicate_resume", 409, resume_id=previous)
            _seed(connection)
            connection.execute(sqlite_insert(resume_blobs).values(
                sha256=digest, storage_key=key, size_bytes=len(data),
            ).on_conflict_do_nothing())
            if target.exists():
                with target.open("rb") as stream:
                    existing = stream.read(MAX_BYTES + 1)
                if hashlib.sha256(existing).hexdigest() != digest:
                    raise CandidateError("resume_storage_integrity_error", 500)
            else:
                self._write(target, data)
            now = now_utc()
            resume_id = connection.scalar(insert(resumes).values(
                candidate_id=1, sha256=digest, original_filename=filename, **values, page_count=result["page_count"],
                uploaded_at=now, updated_at=now, parse_status="pending", parse_warnings=[],
            ).returning(resumes.c.id))
            return self._public(self._resume(connection, resume_id))

    def list_resumes(self, limit: int = 50, offset: int = 0) -> dict:
        with self.engine.connect() as connection:
            result = connection.execute(select(resumes, resume_blobs.c.size_bytes).join(
                resume_blobs, resumes.c.sha256 == resume_blobs.c.sha256,
            ).order_by(resumes.c.id.desc()).limit(limit).offset(offset)).mappings().all()
            total = connection.scalar(select(func.count()).select_from(resumes))
        return {"items": [self._public(row) for row in result], "total": total, "limit": limit, "offset": offset}

    def resume(self, resume_id: int) -> dict:
        with self.engine.connect() as connection:
            return self._public(self._resume(connection, resume_id))

    def patch_resume(self, resume_id: int, patch: ResumePatch) -> dict:
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            self._resume(connection, resume_id)
            if values := patch.model_dump(exclude_unset=True):
                connection.execute(update(resumes).where(resumes.c.id == resume_id).values(**values, updated_at=now_utc()))
            return self._public(self._resume(connection, resume_id))

    def parse(self, resume_id: int) -> dict:
        with self.engine.connect() as connection:
            row = self._resume(connection, resume_id)
            try:
                with self._path(row["storage_key"]).open("rb") as stream:
                    data = stream.read(MAX_BYTES + 1)
            except OSError:
                raise CandidateError("resume_blob_unavailable", 409) from None
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise CandidateError("resume_storage_integrity_error", 500)
        try:
            artifact = run_pdf_worker(data)
        except CandidateError as exc:
            with self.engine.begin() as connection:
                connection.execute(update(resumes).where(
                    resumes.c.id == resume_id, resumes.c.artifact_key.is_(None),
                ).values(parse_status="failed", parse_warnings=[{"code": exc.code}], parsed_at=now_utc(), updated_at=now_utc()))
            raise
        key = f"parsed/{resume_id}-{uuid4().hex}.json"
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            current = self._resume(connection, resume_id)
            old = current["artifact_key"]
            self._write(self._path(key), json.dumps(artifact, ensure_ascii=False).encode())
            fingerprints = set()
            for item in artifact["evidence"]:
                fingerprint = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
                fingerprints.add(fingerprint)
                connection.execute(sqlite_insert(resume_evidence).values(
                    resume_id=resume_id, fingerprint=fingerprint, **item,
                ).on_conflict_do_nothing())
            obsolete = select(resume_evidence.c.id, resume_evidence.c.fingerprint).where(resume_evidence.c.resume_id == resume_id)
            stale_ids = [item.id for item in connection.execute(obsolete) if item.fingerprint not in fingerprints]
            if stale_ids:
                connection.execute(delete(resume_evidence).where(resume_evidence.c.id.in_(stale_ids)))
                self._detach(connection, evidence_ids=set(stale_ids))
            now = now_utc()
            connection.execute(update(resumes).where(resumes.c.id == resume_id).values(
                parsed_at=now, updated_at=now, parse_status=artifact["status"], parse_warnings=artifact["warnings"],
                page_count=artifact["page_count"], artifact_key=key,
            ))
        if old:
            self._remove_file(old)
        return self.resume(resume_id)

    def parsed(self, resume_id: int) -> dict:
        with self.engine.connect() as connection:
            row = self._resume(connection, resume_id)
            if not row["artifact_key"]:
                raise CandidateError("resume_not_parsed", 409)
            try:
                artifact = json.loads(self._path(row["artifact_key"]).read_text(encoding="utf-8"))
            except FileNotFoundError:
                current = self._resume(connection, resume_id)
                if current["artifact_key"] == row["artifact_key"]:
                    raise CandidateError("parsed_artifact_unavailable", 409) from None
                artifact = json.loads(self._path(current["artifact_key"]).read_text(encoding="utf-8"))
            artifact["evidence"] = self.evidence(resume_id=resume_id, active_only=False, connection=connection)
        return artifact

    def _remove_file(self, key: str) -> bool:
        try:
            self._path(key).unlink(missing_ok=True)
        except (OSError, CandidateError):
            return False
        return True

    def delete_resume(self, resume_id: int) -> dict:
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            row = self._resume(connection, resume_id)
            evidence_ids = set(connection.scalars(select(resume_evidence.c.id).where(resume_evidence.c.resume_id == resume_id)))
            connection.execute(delete(resumes).where(resumes.c.id == resume_id))
            self._detach(connection, evidence_ids=evidence_ids)
            if not connection.scalar(select(resumes.c.id).where(resumes.c.sha256 == row["sha256"]).limit(1)):
                connection.execute(delete(resume_blobs).where(resume_blobs.c.sha256 == row["sha256"]))
        complete = not row["artifact_key"] or self._remove_file(row["artifact_key"])
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            if not connection.scalar(select(resume_blobs.c.sha256).where(resume_blobs.c.sha256 == row["sha256"])):
                complete = self._remove_file(row["storage_key"]) and complete
        return {"deleted": True, "files_removed": complete}

    @staticmethod
    def evidence(*, connection, resume_id: int | None = None, active_only: bool = True) -> list[dict]:
        query = select(resume_evidence).join(resumes)
        if active_only:
            query = query.where(resumes.c.active)
        if resume_id is not None:
            query = query.where(resume_evidence.c.resume_id == resume_id)
        return [
            {key: value for key, value in row.items() if key != "fingerprint"}
            for row in connection.execute(query.order_by(resume_evidence.c.id)).mappings()
        ]

    @staticmethod
    def _detach(connection, *, evidence_ids: set[int]) -> None:
        provenance = connection.scalar(select(candidate_profiles.c.field_provenance).where(candidate_profiles.c.id == 1))
        if not provenance:
            return
        for item in provenance.values():
            item["evidence_ids"] = [value for value in item["evidence_ids"] if value not in evidence_ids]
            item["resume_ids"] = list(connection.scalars(select(resume_evidence.c.resume_id).where(
                resume_evidence.c.id.in_(item["evidence_ids"]),
            ).distinct())) if item["evidence_ids"] else []
        connection.execute(update(candidate_profiles).where(candidate_profiles.c.id == 1).values(field_provenance=provenance))

    def profile(self) -> dict:
        with self.engine.connect() as connection:
            row = connection.execute(select(candidate_profiles).where(candidate_profiles.c.id == 1)).mappings().one_or_none()
        if row is None:
            return {"profile": Profile().model_dump(mode="json"), "field_provenance": {}, "updated_at": None}
        return {key: row[key] for key in ("profile", "field_provenance", "updated_at")}

    def patch_profile(
        self, patch: dict, evidence_ids: list[int] | None = None, *, initialize: bool = False,
        initial_preferences: dict | None = None,
    ) -> dict:
        if not isinstance(patch, dict) or set(patch) - set(Profile.model_fields):
            raise CandidateError("invalid_profile_fields")
        if "personal" in patch and not isinstance(patch["personal"], dict):
            raise CandidateError("invalid_personal_details")
        if evidence_ids is not None and (not isinstance(evidence_ids, list) or len(evidence_ids) > 200
                or any(type(item) is not int or item < 1 for item in evidence_ids)):
            raise CandidateError("invalid_evidence_selection")
        if initial_preferences is not None and not initialize:
            raise CandidateError("initial_preferences_require_initialization")
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            initial = connection.scalar(select(candidate_profiles.c.field_provenance).where(candidate_profiles.c.id == 1))
            if initialize and initial:
                raise CandidateError("profile_already_initialized", 409)
            _seed(connection)
            current = connection.execute(select(candidate_profiles).where(candidate_profiles.c.id == 1)).mappings().one()
            existing = current["profile"]
            new_profile = {**existing, **patch}
            if "personal" in patch:
                new_profile["personal"] = {**existing["personal"], **patch["personal"]}
            profile = Profile.model_validate(new_profile).model_dump(mode="json")
            if "skills" in patch:
                aliases = skill_aliases()
                normalized = set()
                for skill in profile["skills"]:
                    skill["normalized_name"] = normalized_skill(skill["normalized_name"] or skill["original_name"], aliases)
                    name = folded(skill["normalized_name"])
                    if name in normalized:
                        raise CandidateError("duplicate_profile_skill")
                    normalized.add(name)
            provenance = current["field_provenance"]
            previously_confirmed = {item for record in provenance.values() for item in record["evidence_ids"]}
            touched = set(patch) - {"personal"}
            touched.update(f"personal.{field}" for field in patch.get("personal", {}))
            for field in touched:
                segment, _, subfield = field.partition(".")
                before = existing.get(segment, {}).get(subfield) if subfield else existing.get(segment)
                after = profile[segment].get(subfield) if subfield else profile[segment]
                if before != after or field not in provenance:
                    provenance[field] = {"method": "manual", "verification": "confirmed", "evidence_ids": [], "resume_ids": []}

            if evidence_ids:
                selected = {item["id"]: item for item in self.evidence(connection=connection, active_only=False)
                            if item["id"] in evidence_ids}
                if set(selected) != set(evidence_ids):
                    raise CandidateError("evidence_not_found")
                for item in selected.values():
                    field = item["field"] if item["field"].startswith("personal.") else item["field"].split(".", 1)[0]
                    if field not in touched or not evidence_matches(profile, item):
                        raise CandidateError("evidence_does_not_match_profile")
                    record = provenance[field]
                    record["method"] = "user_confirmed_extraction"
                    record["evidence_ids"] = sorted(set(record["evidence_ids"]) | {item["id"]})
                    record["resume_ids"] = sorted(set(record["resume_ids"]) | {item["resume_id"]})
                    if field == "skills":
                        for skill in profile["skills"]:
                            if folded(skill["normalized_name"]) == item["entity_key"]:
                                skill["verification"] = "confirmed"
                connection.execute(update(resume_evidence).where(resume_evidence.c.id.in_(evidence_ids)).values(verification="confirmed"))
            detached = previously_confirmed - {item for record in provenance.values() for item in record["evidence_ids"]}
            if detached:
                connection.execute(update(resume_evidence).where(resume_evidence.c.id.in_(detached)).values(verification="unverified"))
            updates = {"profile": profile, "field_provenance": provenance, "updated_at": now_utc()}
            if initial_preferences is not None:
                updates["preferences"] = self._validated_preferences({**current["preferences"], **initial_preferences})
            connection.execute(update(candidate_profiles).where(candidate_profiles.c.id == 1).values(**updates))
        return self.profile()

    def preferences(self) -> dict:
        with self.engine.connect() as connection:
            stored = connection.scalar(select(candidate_profiles.c.preferences).where(candidate_profiles.c.id == 1)) or {}
        config = SearchPreferences.model_validate_json(PREFERENCES_PATH.read_text(encoding="utf-8-sig"))
        defaults = Preferences().model_dump(mode="json")
        defaults.update(target_roles=config.roles, preferred_locations=config.locations + config.additional_locations,
                        employment_types=config.employment_types)
        defaults.update({key: value for key, value in stored.items() if value is not None})
        return {"preferences": defaults, "overrides": stored}

    @staticmethod
    def _validated_preferences(preferences: dict) -> dict:
        from .ingestion import configured_ingestion

        validated = Preferences.model_validate(preferences).model_dump(mode="json")
        values = {key: value for key, value in validated.items() if value is not None}
        configured_ingestion(_shared_preferences(values))
        return values

    def patch_preferences(self, patch: dict) -> dict:
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            _seed(connection)
            current = connection.scalar(select(candidate_profiles.c.preferences).where(candidate_profiles.c.id == 1))
            values = self._validated_preferences({**current, **patch})
            connection.execute(update(candidate_profiles).where(candidate_profiles.c.id == 1).values(preferences=values, updated_at=now_utc()))
        return self.preferences()

    def review(self, group: str | None = None) -> list[dict]:
        with self.engine.connect() as connection:
            evidence = self.evidence(connection=connection)
        grouped = defaultdict(lambda: defaultdict(list))
        for item in evidence:
            section = item["field"].split(".", 1)[0]
            if group is None or section == group:
                grouped[(section, item["entity_key"])][item["field"]].append(item)
        return [
            {"group": group, "entity_key": key, "fields": dict(fields)}
            for (group, key), fields in grouped.items()
        ]

    def conflicts(self) -> list[dict]:
        conflicts = []
        for entity in self.review():
            for field, items in entity["fields"].items():
                if entity["group"] in {"skills", "achievements"}:
                    continue
                sources = {item["resume_id"] for item in items}
                values = {comparison(item["value"]) for item in items}
                if len(sources) > 1 and len(values) > 1:
                    conflicts.append({"field": field, "entity_key": entity["entity_key"], "evidence": items})
        return conflicts


def comparison(value) -> str:
    return folded(value) if isinstance(value, str) else json.dumps(value, sort_keys=True)


def evidence_matches(profile: dict, item: dict) -> bool:
    group, field = item["field"].split(".", 1)
    value = comparison(item["value"])
    if group == "personal":
        return comparison(profile[group].get(field)) == value
    if group == "achievements":
        return any(comparison(entry) == value for entry in profile[group])
    if group == "skills":
        return any(folded(entry["normalized_name"]) == item["entity_key"] for entry in profile[group])
    keys = {"experience": "organization", "education": "institution"}
    for entry in profile[group]:
        identity = folded(entry[keys.get(group, "name")])
        if group == "experience":
            if identity != item["entity_key"].split("|", 1)[0]:
                continue
            evidence_type = item["entity_key"].split("|", 1)[1]
            if evidence_type != "unknown" and entry["employment_type"] != evidence_type:
                continue
        elif identity != item["entity_key"]:
            continue
        entries = entry.get(field)
        if isinstance(entries, list):
            if any(comparison(entry) == value for entry in entries):
                return True
        elif comparison(entries) == value:
            return True
    return False

