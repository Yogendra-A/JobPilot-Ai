"""Comprehensive tests for Smart Job Source Importer (Phase 13B)."""
from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from backend.app.backups import Backups, inspect
from backend.app.candidate_store import CandidateStore
from backend.app.config import PROJECT_ROOT
from backend.app.database import database_engine, migrate
from backend.app.discovery_policy import RestrictedPersistence
from backend.app.importers.ats_discovery import verify_html_vacancy
from backend.app.importers.outbound import OutboundBlockedError, SafeHttpClient, validate_outbound_url
from backend.app.importers.service import (
    CommitImportRequest,
    DiscoveryRequest,
    SourceImporterService,
    TrackDiscoveredRequest,
)
from backend.app.importers.spreadsheet import SpreadsheetParseError, SpreadsheetParser
from backend.app.jobs_api import get_repository
from backend.app.main import app


def _make_xlsx(sheets: dict[str, str], *, rels: dict[str, str] | None = None, extra_entries: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        wb_sheets = []
        wb_rels = []
        for idx, (name, xml_body) in enumerate(sheets.items(), start=1):
            wb_sheets.append(f'<sheet name="{name}" sheetId="{idx}" r:id="rId{idx}"/>')
            wb_rels.append(
                f'<Relationship Id="rId{idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{idx}.xml"/>'
            )
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", xml_body)
            if rels and f"sheet{idx}" in rels:
                zf.writestr(f"xl/worksheets/_rels/sheet{idx}.xml.rels", rels[f"sheet{idx}"])
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(wb_sheets)}</sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{"".join(wb_rels)}</Relationships>',
        )
        for k, v in (extra_entries or {}).items():
            zf.writestr(k, v)
    return buf.getvalue()


def _isolated_service(tmp_path: Path):
    db_path = tmp_path / "test.db"
    engine = database_engine(db_path)
    migrate(engine)
    cand = CandidateStore(engine, tmp_path / "resumes", tmp_path / "temp")
    cand.patch_profile(
        {
            "personal": {"career_level": "Fresher", "current_location": "Bengaluru, India", "work_authorized_countries": ["IN"]},
            "education": [{"institution": "Fictional Institute", "degree": "B.Tech", "field_of_study": "Computer Science", "graduation_date": "2026-08", "graduation_status": "graduated", "cgpa": 8.2, "cgpa_scale": 10}],
            "skills": [{"original_name": "Python", "verification": "confirmed"}, {"original_name": "FastAPI", "verification": "confirmed"}],
        },
        initialize=True,
    )
    return db_path, engine, SourceImporterService(engine, cand)


def test_actual_top30_workbook_extraction():
    path = PROJECT_ROOT / "data" / "Top30_Product_Companies.xlsx"
    if not path.is_file():
        pytest.skip("Top30_Product_Companies.xlsx not present")
    preview = SpreadsheetParser().parse(path.name, path.read_bytes())
    assert preview.format == "xlsx"
    assert len(preview.rows) == 30
    assert all(r.company_name for r in preview.rows)
    assert sum(bool(r.careers_url) for r in preview.rows) == 30
    assert all(r.provenance.get("sheet") == "Top 30 Product Cos" for r in preview.rows)
    assert any("dynamic" in w.lower() for r in preview.rows for w in r.warnings)
    assert any("Lists" in w for w in preview.warnings)


def test_arbitrary_xlsx_csv_and_malicious_guards():
    parser = SpreadsheetParser()
    csv_bytes = b"Notes,Company Name,Careers Page,Recruiter Email,Locations\nAI,Acme Corp,https://boards.greenhouse.io/acmecorp,hr@acme.example,Bengaluru; Remote\nBad,Evil Co,javascript:alert(1),,Mumbai\n"
    prev = parser.parse("custom.csv", csv_bytes)
    assert len(prev.rows) == 2
    assert prev.rows[0].ats_provider == "greenhouse"
    assert prev.rows[0].ats_board_token == "acmecorp"
    assert prev.rows[0].recruiter_info["email"] == "hr@acme.example"
    assert prev.rows[1].careers_url is None
    assert prev.rows[1].errors

    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Banner</t></is></c></row>'
        '<row r="3"><c r="A3" t="inlineStr"><is><t>Employer</t></is></c>'
        '<c r="B3" t="inlineStr"><is><t>Careers</t></is></c>'
        '<c r="C3" t="inlineStr"><is><t>Notes</t></is></c></row>'
        '<row r="4"><c r="A4" t="inlineStr"><is><t>BetaLabs</t></is></c>'
        '<c r="B4" t="inlineStr"><is><t>Portal</t></is></c>'
        '<c r="C4" t="inlineStr"><is><t>ignored</t></is></c></row>'
        '</sheetData>'
        '<hyperlinks><hyperlink ref="B4" r:id="rId1"/></hyperlinks>'
        '</worksheet>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        'Target="https://jobs.lever.co/betalabs" TargetMode="External"/>'
        '</Relationships>'
    )
    xlsx_bytes = _make_xlsx({"Companies": sheet1}, rels={"sheet1": rels})
    xprev = parser.parse("arbitrary.xlsx", xlsx_bytes)
    assert len(xprev.rows) == 1
    assert xprev.rows[0].ats_provider == "lever"
    assert xprev.rows[0].ats_board_token == "betalabs"

    with pytest.raises(SpreadsheetParseError):
        parser.parse("macro.xlsm", b"PK\x03\x04")
    with pytest.raises(SpreadsheetParseError):
        parser.parse("empty.csv", b"")
    macro_xlsx = _make_xlsx({"S1": sheet1}, extra_entries={"xl/vbaProject.bin": b"macro"})
    with pytest.raises(SpreadsheetParseError):
        parser.parse("vba.xlsx", macro_xlsx)


@pytest.mark.asyncio
async def test_outbound_ssrf_and_redirect_guards():
    with pytest.raises(OutboundBlockedError):
        validate_outbound_url("http://127.0.0.1/admin", resolve_dns=False)
    with pytest.raises(OutboundBlockedError):
        validate_outbound_url("https://169.254.169.254/latest/meta-data", resolve_dns=False)
    with pytest.raises(OutboundBlockedError):
        validate_outbound_url("https://example.com:8443/jobs", resolve_dns=False)

    def handler(request: httpx.Request) -> httpx.Response:
        if "redirect" in str(request.url):
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/internal"})
        return httpx.Response(200, text="x" * 2048)

    client = SafeHttpClient(transport=httpx.MockTransport(handler), resolve_dns=False, min_host_interval=0, max_bytes=1024)
    with pytest.raises(OutboundBlockedError):
        await client.get("https://example.com/redirect")
    with pytest.raises(OutboundBlockedError):
        await client.get("https://example.com/large")


def test_idempotent_import_provenance_and_exclusions(tmp_path: Path):
    _, _, svc = _isolated_service(tmp_path)
    csv1 = b"Company,Careers URL,Notes\nAlpha AI,https://boards.greenhouse.io/alpha,Initial note\nSkip Co,https://example.com/careers,\n"
    p1 = svc.preview_upload("batch1.csv", csv1)
    p1.rows[1].excluded = True
    res1 = svc.commit_import(CommitImportRequest(filename=p1.filename, file_hash=p1.file_hash, format="csv", rows=p1.rows))
    assert res1["inserted"] == 1

    wl = svc.list_watchlist()
    assert len(wl) == 1
    svc.update_watchlist(wl[0]["id"], type("P", (), {"company_name": None, "company_type": None, "locations": None, "notes": "User edited note", "careers_url": None, "direct_job_url": None, "active": None})())

    csv2 = b"Company,Careers URL,Notes\nAlpha AI,https://boards.greenhouse.io/alpha,New note should not overwrite\n"
    p2 = svc.preview_upload("batch2.csv", csv2)
    assert p2.rows[0].duplicate is True
    res2 = svc.commit_import(CommitImportRequest(filename=p2.filename, file_hash=p2.file_hash, format="csv", rows=p2.rows))
    assert res2["updated"] == 1
    wl2 = svc.list_watchlist()
    assert wl2[0]["notes"] == "User edited note"
    assert len(wl2[0]["provenance"]["imports"]) == 2


@pytest.mark.asyncio
async def test_discovery_verification_matching_partial_failure_and_tracker(tmp_path: Path):
    _, engine, svc = _isolated_service(tmp_path)
    csv_bytes = (
        b"Company,Careers URL\n"
        b"GreenCo,https://boards.greenhouse.io/greenco\n"
        b"PortalCo,https://portalco.example/careers\n"
        b"FailCo,https://failco.example/careers\n"
    )
    prev = svc.preview_upload("sources.csv", csv_bytes)
    svc.commit_import(CommitImportRequest(filename=prev.filename, file_hash=prev.file_hash, format="csv", rows=prev.rows))

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.greenhouse.io/v1/boards/greenco/jobs" in url:
            return httpx.Response(200, json={"jobs": [
                {"id": 1, "title": "Junior Python Engineer", "absolute_url": "https://boards.greenhouse.io/greenco/jobs/1", "location": {"name": "Bengaluru"}, "content": "<p>Freshers welcome. Python and FastAPI required.</p>"},
                {"id": 2, "title": "Staff Architect", "absolute_url": "https://boards.greenhouse.io/greenco/jobs/2", "location": {"name": "Bengaluru"}, "content": "<p>Requires 6+ years experience.</p>"},
            ]})
        if "portalco.example/careers" in url:
            html = '<html><body><script type="application/ld+json">{"@type":"JobPosting","title":"AI Intern","description":"Python fresher role","url":"https://portalco.example/jobs/9"}</script></body></html>'
            return httpx.Response(200, text=html, headers={"Content-Type": "text/html"})
        return httpx.Response(503, text="Service Unavailable")

    client = SafeHttpClient(transport=httpx.MockTransport(handler), resolve_dns=False, min_host_interval=0)
    req = DiscoveryRequest()
    run_id, targets = svc.create_discovery_run(req)
    run = await svc.execute_discovery_run(run_id, targets, req, http_client=client)
    assert run["status"] == "partial_failure"
    assert run["progress"]["failed"] == 1
    assert run["progress"]["completed"] == 2
    vacs = run["results"]["vacancies"]
    assert any(v["title"] == "Junior Python Engineer" and v["eligibility"] == "ELIGIBLE" and v["vacancy_status"] == "verified_active" for v in vacs)
    assert any(v["title"] == "Staff Architect" and v["eligibility"] == "INELIGIBLE" for v in vacs)

    # HTTP 200 without listing evidence must NOT be verified_active
    status, _, _ = verify_html_vacancy(200, "<html><body>Welcome to our company</body></html>", "https://example.com/careers")
    assert status == "unverified"
    closed_status, _, _ = verify_html_vacancy(200, "<html><body>This job is no longer available.</body></html>", "https://example.com/jobs/1")
    assert closed_status == "closed"

    # Explicit Tracker handoff & HiringAnt policy enforcement
    target_vac = next(v for v in vacs if v["title"] == "Junior Python Engineer")
    tracked = svc.save_to_tracker(TrackDiscoveredRequest(
        company_name=target_vac["company_name"],
        title=target_vac["title"],
        location=target_vac["location"],
        description=target_vac["description"],
        application_url=target_vac["application_url"],
        source_url=target_vac["source_url"],
        source_kind=target_vac["source_kind"],
        vacancy_status=target_vac["vacancy_status"],
    ))
    assert tracked["application"]["status"] == "SHORTLISTED"

    with pytest.raises(RestrictedPersistence):
        svc.save_to_tracker(TrackDiscoveredRequest(
            company_name="Acme",
            title="Engineer",
            source_kind="hiringant",
            application_url="https://hiringant.ai/jobs/123",
        ))


def test_migration_0007_to_0008_and_backup_restore(tmp_path: Path):
    db_path = tmp_path / "upgrade.db"
    engine = database_engine(db_path)
    cfg = Config()
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "backend/migrations"))
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA journal_mode=WAL")
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0007")
        conn.commit()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO companies (identity, name, normalized_name, created_at, updated_at) "
            "VALUES ('company:legacy co', 'Legacy Co', 'legacy co', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        conn.commit()

    migrate(engine)
    assert inspect(db_path)["revision"] == "0008"
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT name FROM companies").fetchall() == [("Legacy Co",)]

    backups = Backups(db_path, tmp_path / "backups")
    snap = backups.create()
    assert snap["revision"] == "0008"
    restored = backups.restore(snap["name"], snap["name"])
    assert restored["restored"]["revision"] == "0008"
