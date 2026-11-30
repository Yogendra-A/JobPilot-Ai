"""Manage the local candidate profile and resume versions."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from pydantic import ValidationError

from backend.app.candidate_models import Preferences, Profile, ResumeMetadata
from backend.app.candidate_store import CandidateError, CandidateStore
from backend.app.config import PROJECT_ROOT
from backend.app.jobs_api import get_repository
from backend.app.resume_parser import MAX_BYTES

PRIVATE_TEMPLATE = PROJECT_ROOT / "config" / "candidate_profile.local.json"


def commands() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="command", required=True)
    upload = actions.add_parser("import")
    upload.add_argument("path", type=Path)
    upload.add_argument("--name")
    upload.add_argument("--type", dest="resume_type", choices=("AI_ML", "SOFTWARE_ENGINEERING", "GENERAL", "CUSTOM"), default="GENERAL")
    upload.add_argument("--role", action="append", dest="roles")
    upload.add_argument("--version-label")
    upload.add_argument("--inactive", action="store_true")
    upload.add_argument("--reuse", action="store_true")
    for name in ("parse", "parsed", "delete"):
        actions.add_parser(name).add_argument("resume_id", type=int)
    actions.add_parser("list")
    actions.add_parser("show")
    actions.add_parser("skills")
    actions.add_parser("conflicts")
    actions.add_parser("validate")
    actions.add_parser("preferences")
    for name in ("profile-update", "preferences-update"):
        actions.add_parser(name).add_argument("file", type=Path)
    actions.add_parser("profile-init").add_argument("file", type=Path, nargs="?", default=PRIVATE_TEMPLATE)
    return parser


def run(args, store: CandidateStore) -> dict:
    command = args.command
    if command == "import":
        with args.path.open("rb") as source:
            data = source.read(MAX_BYTES + 1)
        metadata = ResumeMetadata(name=args.name or args.path.stem, resume_type=args.resume_type,
                                  target_roles=args.roles, active=not args.inactive, version_label=args.version_label)
        return store.upload(data, args.path.name, metadata, reuse=args.reuse)
    if command == "parse":
        return store.parse(args.resume_id)
    if command == "parsed":
        return store.parsed(args.resume_id)
    if command == "delete":
        return store.delete_resume(args.resume_id)
    if command == "list":
        return store.list_resumes()
    if command == "show":
        return store.profile()
    if command == "skills":
        return {"items": store.profile()["profile"]["skills"], "suggestions": store.review("skills")}
    if command == "conflicts":
        return {"items": store.conflicts()}
    if command == "validate":
        profile = Profile.model_validate(store.profile()["profile"])
        inventory = store.list_resumes()
        # The response identifies missing fields without printing candidate values.
        return {"valid": True, "missing_personal_fields": [key for key, value in profile.personal.model_dump().items() if value is None],
                "education_records": len(profile.education), "experience_records": len(profile.experience),
                "resume_count": inventory["total"], "conflict_count": len(store.conflicts())}
    if command == "preferences":
        return store.preferences()
    payload = json.loads(args.file.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise CandidateError("expected_json_object")
    if command == "preferences-update":
        return store.patch_preferences(payload)
    if command == "profile-update":
        return store.patch_profile(payload, payload.pop("confirm_evidence_ids", []))
    profile = Profile.model_validate(payload["profile"]).model_dump(mode="json", exclude_unset=True)
    preferences = Preferences.model_validate(payload.get("preferences", {})).model_dump(mode="json", exclude_unset=True)
    store.patch_profile(profile, initialize=True, initial_preferences=preferences)
    return {"initialized": True}


def main() -> int:
    args = commands().parse_args()
    repository = get_repository()
    store = CandidateStore(repository.engine, PROJECT_ROOT / "data" / "resumes", PROJECT_ROOT / "cache" / "temp")
    try:
        print(json.dumps(run(args, store), ensure_ascii=True, indent=2))
    except CandidateError as exc:
        result = {"error": exc.code}
        if exc.resume_id is not None:
            result["resume_id"] = exc.resume_id
        print(json.dumps(result))
        return 2
    except (OSError, ValidationError, ValueError, KeyError) as exc:
        print(json.dumps({"error": "invalid_local_input", "kind": type(exc).__name__}))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
