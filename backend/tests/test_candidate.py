from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject
from sqlalchemy import inspect, text

from backend.app.candidate_api import get_candidate_store
from backend.app.candidate_models import ResumeMetadata, ResumePatch
from backend.app.candidate_store import CandidateError, CandidateStore, safe_filename, stored_search_preferences
from backend.app.config import PROJECT_ROOT
from backend.app.database import database_engine, migrate
from backend.app.ingestion import configured_ingestion, search_plan
from backend.app.main import app
from backend.app.resume_parser import MAX_BYTES, extract_pdf
from backend.app.skills import normalized_skill, skill_aliases


@pytest.fixture
def store():
    root = PROJECT_ROOT / "cache" / "temp"
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as directory:
        path = Path(directory)
        engine = database_engine(path / "test.db")
        migrate(engine)
        try:
            yield CandidateStore(engine, path / "resumes", path / "temp")
        finally:
            engine.dispose()


def pdf(body: str | None = None, *, scanned: bool = False) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=800)
    name = NameObject
    content = None
    if body and scanned:
        image = DecodedStreamObject()
        image.update({name("/Type"): name("/XObject"), name("/Subtype"): name("/Image"),
                      name("/Width"): NumberObject(2), name("/Height"): NumberObject(2),
                      name("/ColorSpace"): name("/DeviceGray"), name("/BitsPerComponent"): NumberObject(8)})
        image.set_data(b"\x00\xff\xff\x00")
        page[name("/Resources")] = DictionaryObject({name("/XObject"): DictionaryObject({name("/I0"): writer._add_object(image)})})
        content = b"q 100 0 0 100 50 600 cm /I0 Do Q"
    elif body:
        font = DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"), name("/BaseFont"): name("/Helvetica")})
        page[name("/Resources")] = DictionaryObject({name("/Font"): DictionaryObject({name("/F1"): writer._add_object(font)})})
        lines = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in body.splitlines()]
        commands = "BT /F1 10 Tf 12 TL 40 750 Td " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
        content = commands.encode("ascii")
    if content:
        stream = DecodedStreamObject()
        stream.set_data(content)
        page[name("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def resume_text(email="alex@example.invalid", score="8.00"):
    return (
        "Contact Information\nName: Alex Fixture\nEmail: " + email +
        "\nSummary\nWrites and tests services.\nEducation\nInstitution: Example University\n"
        "Degree: B.Tech\nGraduation Date: August 2026\nCGPA: " + score + " / 10\n"
        "Internships\nOrganization: Example Labs\nRole: Development Intern\nStart Date: February 2026\n"
        "End Date: May 2026\nProjects\nName: Search Prototype\nDescription: Local experiment\n"
        "Technical Skills\nLanguages: JS, React.js, Postgres, Gen AI, AWS\n"
        "Hackathons\nName: Example Sprint\nParticipation: Participant\n"
        "Achievements\nCompleted a local course.\n"
    )


def upload(store, data, kind="AI_ML", *, reuse=False):
    return store.upload(data, "fixture.pdf", ResumeMetadata(name="Fictional resume", resume_type=kind), reuse=reuse)


def test_schema_and_catalog_tables_coexist(store):
    assert {"resumes", "resume_evidence", "resume_blobs", "candidate_profiles", "jobs"} <= set(inspect(store.engine).get_table_names())
    migrate(store.engine)
    with store.engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0008"


@pytest.mark.parametrize("filename", ["../resume.pdf", "..\\resume.pdf", "C:\\resume.pdf", "nested/name.pdf", "NUL.pdf", "a\x00.pdf", "hello.exe", ".pdf"])
def test_unsafe_names(filename):
    with pytest.raises(CandidateError, match="invalid_pdf_filename"):
        safe_filename(filename)
    assert safe_filename("Candidate Resume.PDF") == "Candidate Resume.PDF"


def test_reject_invalid_and_oversize_files(store):
    with pytest.raises(CandidateError, match="invalid_pdf"):
        upload(store, b"%PDF-1.7\nnot a valid document")
    with pytest.raises(CandidateError) as error:
        upload(store, b"x" * (MAX_BYTES + 1))
    assert error.value.status == 413
    assert store.list_resumes()["total"] == 0


def test_versions_share_a_blob_only_on_explicit_reuse(store):
    data = pdf(resume_text())
    first = upload(store, data)
    assert first["size_bytes"] == len(data)
    assert first["page_count"] == 1 and first["parse_status"] == "pending"
    assert "AI Engineer" in first["target_roles"]
    assert "storage_key" not in first
    with pytest.raises(CandidateError) as duplicate:
        upload(store, data)
    assert duplicate.value.status == 409 and duplicate.value.resume_id == first["id"]
    second = upload(store, data, "SOFTWARE_ENGINEERING", reuse=True)
    assert second["version"] > first["version"] and second["sha256"] == first["sha256"]
    assert "Backend Engineer" in second["target_roles"]
    assert len(list((store.root / "files").iterdir())) == 1
    patched = store.patch_resume(second["id"], ResumePatch(active=False, target_roles=["AI Engineer"], version_label="v2"))
    assert patched["active"] is False and patched["target_roles"] == ["AI Engineer"]


def test_local_parse_keeps_text_sections_and_provenance(store):
    record = upload(store, pdf(resume_text()))
    parsed = store.parse(record["id"])
    artifact = store.parsed(record["id"])
    assert parsed["parse_status"] == "parsed" and parsed["parsed_at"]
    assert "Alex Fixture" in artifact["original_text"]
    assert "Technical Skills" in artifact["normalized_text"]
    sections = {item["section"] for item in artifact["sections"]}
    assert {"contact_information", "summary", "education", "internships", "projects", "technical_skills", "hackathons"} <= sections
    assert [item["value"] for item in artifact["evidence"] if item["field"] == "experience.employment_type"] == ["internship"]
    assert [item["value"] for item in artifact["evidence"] if item["field"] == "hackathons.participation_type"] == ["Participant"]
    assert {item["entity_key"] for item in store.review("skills")} >= {"javascript", "react", "postgresql", "generative ai", "aws"}
    assert not store.profile()["profile"]["experience"]
    assert all(item["resume_id"] == record["id"] and item["page"] == 1 for item in artifact["evidence"])


@pytest.mark.parametrize(("body", "scanned", "expected"), [(None, False, "empty"), ("Scanned text", True, "needs_ocr")])
def test_blank_and_scanned_pdfs(body, scanned, expected):
    value = extract_pdf(pdf(body, scanned=scanned))
    assert value["status"] == expected and value["warnings"]
    assert not value["sections"] and not value["evidence"]


def test_skill_aliases_do_not_merge_related_tools():
    alias = skill_aliases()
    pairs = {"JS": "JavaScript", "TS": "TypeScript", "React.js": "React", "REST API": "REST APIs",
             "Scikit Learn": "Scikit-learn", "Postgres": "PostgreSQL", "Gen AI": "Generative AI",
             "Retrieval Augmented Generation": "RAG", "Large Language Models": "LLMs", "Server-Sent Events": "SSE"}
    assert {key: normalized_skill(key, alias) for key in pairs} == pairs
    for independent in ("AWS", "Azure", "TensorFlow", "PyTorch", "Java", "FastAPI", "Django", "Next.js", "MySQL"):
        assert normalized_skill(independent, alias) == independent


def test_conflicting_evidence_and_confirmed_values_survive_reparse_and_deletion(store):
    left = upload(store, pdf(resume_text()))
    right = upload(store, pdf(resume_text("other@example.invalid", "8.25")), "SOFTWARE_ENGINEERING")
    store.parse(left["id"])
    store.parse(right["id"])
    candidates = store.conflicts()
    assert {entry["field"] for entry in candidates} == {"personal.email", "education.cgpa"}
    assert len(store.review("experience")) == 1
    email = next(item for item in store.parsed(left["id"])["evidence"] if item["field"] == "personal.email")
    result = store.patch_profile({"personal": {"email": "alex@example.invalid"}}, [email["id"]])
    assert result["field_provenance"]["personal.email"]["method"] == "user_confirmed_extraction"
    skill = next(item for item in store.parsed(left["id"])["evidence"] if item["entity_key"] == "javascript")
    result = store.patch_profile({"skills": [{"original_name": "JS"}]}, [skill["id"]])
    assert result["profile"]["skills"][0]["verification"] == "confirmed"
    store.parse(left["id"])
    store.parse(right["id"])
    assert store.profile()["profile"]["personal"]["email"] == "alex@example.invalid"
    assert any(item["id"] == email["id"] and item["verification"] == "confirmed"
               for item in store.parsed(left["id"])["evidence"])
    outcome = store.delete_resume(left["id"])
    assert outcome == {"deleted": True, "files_removed": True}
    assert not store.conflicts()
    assert store.profile()["profile"]["personal"]["email"] == "alex@example.invalid"
    assert not store.profile()["field_provenance"]["personal.email"]["evidence_ids"]


def test_shared_file_is_removed_when_last_version_is_deleted(store):
    data = pdf(resume_text())
    first = upload(store, data)
    second = upload(store, data, "GENERAL", reuse=True)
    assert store.delete_resume(first["id"])["files_removed"]
    assert len(list((store.root / "files").iterdir())) == 1
    store.parse(second["id"])
    assert store.delete_resume(second["id"])["files_removed"]
    assert not list((store.root / "files").iterdir())
    assert not list((store.root / "parsed").iterdir())


def test_profile_validation_and_preference_integration(store):
    experience = {"organization": "Example Labs", "role": "Research Intern", "employment_type": "internship",
                  "start_date": "2026-02", "end_date": "2026-05"}
    projects = [{"name": "Local Test", "technologies": ["Python"]}]
    store.patch_profile({"experience": [experience], "projects": projects, "skills": [{"original_name": "JS"}]})
    result = store.profile()["profile"]
    assert len(result["experience"]) == 1 and len(result["projects"]) == 1
    assert result["experience"][0]["employment_type"] == "internship"
    assert result["skills"][0]["normalized_name"] == "JavaScript" and result["skills"][0]["proficiency"] is None
    with pytest.raises(ValueError, match="Duplicate records"):
        store.patch_profile({"experience": [experience, {**experience, "organization": "example labs"}]})
    store.patch_preferences({"preferred_locations": ["Chennai"], "target_roles": ["Python Developer"],
                             "work_modes": ["hybrid"], "employment_types": ["contract"]})
    config = configured_ingestion(stored_search_preferences(store.engine))
    assert config.cities == ["Chennai"] and not config.remote_india
    assert config.roles == ["Python Developer"] and config.employment_types == ["contract"]
    assert search_plan(config)[0].work_mode == "hybrid"
    store.patch_preferences({"preferred_locations": None, "work_modes": None})
    assert configured_ingestion(stored_search_preferences(store.engine)).remote_india


def test_resume_and_profile_endpoints_are_local_and_private(store, monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, get_candidate_store, lambda: store)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 54321)) as client:
        assert client.get("/api/profile", headers={"Host": "example.invalid"}).status_code == 403
        assert client.get("/api/profile", headers={"Origin": "https://example.invalid"}).status_code == 403
        assert client.post("/api/resumes/upload", content="text").status_code == 415
        assert client.post("/api/resumes/upload", headers={"Content-Type": "application/pdf", "Content-Length": str(MAX_BYTES + 5)}).status_code == 413
        headers = {"Content-Type": "application/pdf", "X-Resume-Metadata": '{"filename":"fixture.pdf","resume_type":"AI_ML"}'}
        response = client.post("/api/resumes/upload", headers=headers, content=pdf(resume_text()))
        assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
        resume = response.json()
        path = f"/api/resumes/{resume['id']}"
        assert client.get(path + "/parsed").status_code == 409
        assert client.patch(path, json={"name": "Local fixture"}).status_code == 200
        assert client.post(path + "/parse").status_code == 200
        assert client.get(path + "/parsed").json()["sections"]
        assert client.get("/api/resumes").json()["total"] == 1
        assert client.get("/api/profile/skills").json()["suggestions"]
        assert client.get("/api/profile/experience").json()["suggestions"]
        assert client.get("/api/profile/education").json()["suggestions"]
        assert client.get("/api/profile/projects").json()["suggestions"]
        assert client.get("/api/profile/conflicts").json() == {"items": []}
        assert client.patch("/api/profile/preferences", json={"work_modes": ["remote"]}).status_code == 200
        assert client.get("/api/profile/preferences").json()["preferences"]["work_modes"] == ["remote"]
        invalid = client.patch("/api/profile", json={"personal": {"email": "fictional-secret"}})
        assert invalid.status_code == 422 and "fictional-secret" not in invalid.text
        assert client.patch("/api/profile", json={"personal": {"name": "Alex Fixture"}}).status_code == 200
        assert client.delete(path).json()["files_removed"]
        assert client.get(path).status_code == 404


def test_profile_initialization_is_atomic_and_refuses_overwrites(store):
    profile = {"personal": {"name": "Alex Fixture"}}
    with pytest.raises(ValueError, match="At least one city or Remote India"):
        store.patch_profile(profile, initialize=True,
                            initial_preferences={"preferred_locations": ["Remote India"], "work_modes": ["onsite"]})
    assert store.profile()["updated_at"] is None
    store.patch_profile(profile, initialize=True, initial_preferences={"preferred_locations": ["Chennai"]})
    assert store.preferences()["preferences"]["preferred_locations"] == ["Chennai"]
    with pytest.raises(CandidateError, match="profile_already_initialized"):
        store.patch_profile({"personal": {"name": "Another Fixture"}}, initialize=True)
    assert store.profile()["profile"]["personal"]["name"] == "Alex Fixture"

