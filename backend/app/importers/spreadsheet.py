"""Deterministic, formula-safe XLSX and CSV parser with dynamic header detection."""
from __future__ import annotations

import csv
import hashlib
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from ..job_normalization import clean, folded
from ..web_urls import parse_web_url
from .base import ImportPreview, ParsedSourceRow

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_ZIP_ENTRIES = 50
MAX_UNCOMPRESSED_BYTES = 20 * 1024 * 1024
MAX_ROWS_PER_SHEET = 10_000

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS = {"m": _NS_MAIN, "r": _NS_REL}

_STATIC_HYPERLINK_RE = re.compile(
    r'^\s*=?\s*HYPERLINK\s*\(\s*"(https?://[^"]+)"\s*(?:,|;)',
    re.IGNORECASE,
)
_ANY_HYPERLINK_RE = re.compile(r"^\s*=?\s*HYPERLINK\s*\(", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SCHEME_LIKE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:|//")

_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "company": ("company", "company name", "organization", "employer", "firm"),
    "company_type": ("type", "company type", "category", "sector", "tier"),
    "locations": ("location", "locations", "main india hubs", "hubs", "city", "cities", "hq"),
    "notes": ("what they build", "notes", "description", "domain", "focus", "summary", "product"),
    "careers_url": ("official careers portal", "careers", "careers url", "career page", "career portal", "careers link", "website"),
    "direct_job_url": ("job url", "direct job url", "job link", "opening url", "posting url", "apply url", "jobs url", "linkedin jobs"),
    "recruiter_name": ("recruiter", "recruiter name", "contact", "contact name", "hiring manager"),
    "recruiter_email": ("recruiter email", "contact email", "email"),
    "recruiter_url": ("recruiter linkedin", "recruiter url", "contact linkedin", "linkedin profile"),
}


class SpreadsheetParseError(ValueError):
    """Raised when an uploaded file is malformed, unsupported, or exceeds safety limits."""


def detect_ats(url: str | None) -> tuple[str | None, str | None]:
    if not url:
        return None, None
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    segments = [seg for seg in parts.path.split("/") if seg]
    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io", "api.greenhouse.io"}:
        token = segments[2] if host == "api.greenhouse.io" and len(segments) >= 3 and segments[1] == "boards" else (segments[0] if segments else None)
        if token and re.fullmatch(r"[A-Za-z0-9_-]{2,80}", token):
            return "greenhouse", token
    if host in {"jobs.lever.co", "api.lever.co"}:
        token = segments[2] if host == "api.lever.co" and len(segments) >= 3 and segments[1] == "postings" else (segments[0] if segments else None)
        if token and re.fullmatch(r"[A-Za-z0-9_.-]{2,80}", token):
            return "lever", token
    if host == "jobs.ashbyhq.com" and segments:
        token = segments[0]
        if re.fullmatch(r"[A-Za-z0-9_.-]{2,80}", token):
            return "ashby", token
    return "custom", None


def _col_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _match_header_role(text: str) -> str | None:
    norm = re.sub(r"\s+", " ", re.sub(r"[()\[\]/·→:_-]+", " ", folded(text))).strip()
    if not norm:
        return None
    for role, aliases in _HEADER_ALIASES.items():
        if norm in aliases:
            return role
    for role, aliases in _HEADER_ALIASES.items():
        if any(norm.startswith(alias + " ") or (" " + alias in norm) for alias in aliases if len(alias) >= 5):
            return role
    return None


@dataclass
class _CellValue:
    text: str
    hyperlink: str | None = None
    dynamic_formula: bool = False
    formula_ignored: bool = False


def _validate_url_or_error(raw: str | None, field: str, errors: list[str]) -> str | None:
    if not raw:
        return None
    try:
        parsed = parse_web_url(raw)
        return str(parsed)
    except ValueError:
        errors.append(f"Invalid or unsafe URL in {field}.")
        return None


def _merge_cells_set(sroot: ET.Element) -> set[tuple[int, int]]:
    merged: set[tuple[int, int]] = set()
    for mc in sroot.findall(".//m:mergeCell", _NS):
        ref = mc.attrib.get("ref", "")
        if ":" not in ref:
            continue
        start, end = ref.split(":", 1)
        c1, r1 = _col_index(start), int("".join(ch for ch in start if ch.isdigit()) or 0)
        c2, r2 = _col_index(end), int("".join(ch for ch in end if ch.isdigit()) or 0)
        if c2 - c1 >= 2:
            for rr in range(r1, r2 + 1):
                for cc in range(c1, c2 + 1):
                    merged.add((rr, cc))
    return merged


_URL_RE = re.compile(r"https?://[^\s<>\"'()]+", re.IGNORECASE)


def _extract_rows_from_grid(
    *,
    filename: str,
    sheet_name: str,
    grid: dict[int, dict[int, _CellValue]],
    start_row_index: int = 1,
    merged_wide: set[tuple[int, int]] | None = None,
) -> tuple[list[ParsedSourceRow], list[str]]:
    warnings: list[str] = []
    if not grid:
        return [], warnings

    best_row_num = None
    best_score = 0
    best_map: dict[int, str] = {}
    for rnum in sorted(grid)[:40]:
        row = grid[rnum]
        mapping: dict[int, str] = {}
        for cidx, cell in row.items():
            role = _match_header_role(cell.text)
            if role and role not in mapping.values():
                mapping[cidx] = role
        score = len(mapping) + (2 if "company" in mapping.values() else 0)
        if "company" in mapping.values() and len(mapping) >= 2 and score > best_score:
            best_score = score
            best_row_num = rnum
            best_map = mapping

    if best_row_num is None:
        warnings.append(f"Sheet '{sheet_name}' skipped: no company table header detected.")
        return [], warnings

    rows_out: list[ParsedSourceRow] = []
    company_col = next(cidx for cidx, role in best_map.items() if role == "company")
    prev_rnum = best_row_num
    saw_gap_after_data = False
    for rnum in sorted(grid):
        if rnum <= best_row_num:
            continue
        if rows_out and rnum - prev_rnum > 1:
            saw_gap_after_data = True
        prev_rnum = rnum
        if merged_wide and (rnum, company_col) in merged_wide:
            if rows_out:
                saw_gap_after_data = True
            continue
        raw_row = grid[rnum]
        by_role: dict[str, _CellValue] = {
            role: raw_row[cidx] for cidx, role in best_map.items() if cidx in raw_row
        }
        company_cell = by_role.get("company")
        company_name = clean(company_cell.text) if company_cell else None
        if not company_name:
            continue

        has_other_data = any(
            role != "company" and (cell.hyperlink or cell.dynamic_formula or clean(cell.text))
            for role, cell in by_role.items()
        )
        if saw_gap_after_data and not has_other_data:
            break

        row_errors: list[str] = []
        row_warnings: list[str] = []

        careers_cell = by_role.get("careers_url")
        raw_careers = careers_cell.hyperlink if careers_cell else None
        if not raw_careers and careers_cell:
            if m := _URL_RE.search(careers_cell.text):
                raw_careers = m.group(0)
            elif _SCHEME_LIKE_RE.match(careers_cell.text.strip()):
                raw_careers = careers_cell.text.strip()
        careers_url = _validate_url_or_error(raw_careers, "careers_url", row_errors)

        job_cell = by_role.get("direct_job_url")
        raw_job = job_cell.hyperlink if job_cell else None
        if not raw_job and job_cell:
            if m := _URL_RE.search(job_cell.text):
                raw_job = m.group(0)
            elif _SCHEME_LIKE_RE.match(job_cell.text.strip()):
                raw_job = job_cell.text.strip()
        direct_job_url = _validate_url_or_error(raw_job, "direct_job_url", row_errors)

        for label, cell in by_role.items():
            if cell.dynamic_formula:
                row_warnings.append(f"Dynamic formula in '{label}' was not executed.")
            elif cell.formula_ignored:
                row_warnings.append(f"Non-literal formula in '{label}' was ignored.")

        recruiter_info: dict[str, Any] = {}
        if rec_name := (clean(by_role["recruiter_name"].text) if "recruiter_name" in by_role else None):
            recruiter_info["name"] = rec_name
        if "recruiter_email" in by_role:
            if email_m := _EMAIL_RE.search(by_role["recruiter_email"].text):
                recruiter_info["email"] = email_m.group(0)
        if "recruiter_url" in by_role:
            rcell = by_role["recruiter_url"]
            raw_rurl = rcell.hyperlink or (_URL_RE.search(rcell.text).group(0) if _URL_RE.search(rcell.text) else None)
            if rurl := _validate_url_or_error(raw_rurl, "recruiter_url", row_errors):
                recruiter_info["url"] = rurl

        loc_text = clean(by_role["locations"].text) if "locations" in by_role else None
        locations = [clean(part) for part in re.split(r"[,;/|]+", loc_text) if clean(part)] if loc_text else []

        ats_provider, ats_token = detect_ats(careers_url or direct_job_url)
        if row_errors:
            confidence = "low"
        elif careers_url and ats_provider in {"greenhouse", "lever", "ashby"}:
            confidence = "high"
        elif careers_url or direct_job_url:
            confidence = "high"
        else:
            confidence = "medium"

        rows_out.append(
            ParsedSourceRow(
                row_index=start_row_index + len(rows_out),
                company_name=company_name,
                company_type=clean(by_role["company_type"].text) if "company_type" in by_role else None,
                locations=locations,
                notes=clean(by_role["notes"].text) if "notes" in by_role else None,
                careers_url=careers_url,
                direct_job_url=direct_job_url,
                ats_provider=ats_provider,  # type: ignore[arg-type]
                ats_board_token=ats_token,
                recruiter_info=recruiter_info,
                confidence=confidence,  # type: ignore[arg-type]
                errors=row_errors,
                warnings=row_warnings,
                provenance={
                    "filename": filename,
                    "sheet": sheet_name,
                    "source_row": rnum,
                    "header_row": best_row_num,
                    "columns": {str(c): role for c, role in best_map.items()},
                },
            )
        )
    return rows_out, warnings


class SpreadsheetParser:
    """Deterministic parser for .xlsx and .csv job source files."""

    supported_formats: tuple[str, ...] = ("xlsx", "csv")

    def can_parse(self, filename: str, content: bytes) -> bool:
        lower = filename.lower()
        return lower.endswith((".xlsx", ".csv"))

    def parse(self, filename: str, content: bytes) -> ImportPreview:
        if not content:
            raise SpreadsheetParseError("Uploaded file is empty.")
        if len(content) > MAX_UPLOAD_BYTES:
            raise SpreadsheetParseError(f"File exceeds maximum size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
        lower = filename.lower()
        if lower.endswith(".xlsm"):
            raise SpreadsheetParseError("Macro-enabled workbooks (.xlsm) are not permitted.")
        file_hash = hashlib.sha256(content).hexdigest()
        if lower.endswith(".csv"):
            return self._parse_csv(filename, file_hash, content)
        if lower.endswith(".xlsx"):
            return self._parse_xlsx(filename, file_hash, content)
        raise SpreadsheetParseError("Unsupported file format. Upload .xlsx or .csv.")

    def _parse_csv(self, filename: str, file_hash: str, content: bytes) -> ImportPreview:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("latin-1", errors="replace")
        reader = csv.reader(io.StringIO(text))
        grid: dict[int, dict[int, _CellValue]] = {}
        for ridx, row in enumerate(reader, start=1):
            if ridx > MAX_ROWS_PER_SHEET:
                raise SpreadsheetParseError(f"CSV exceeds {MAX_ROWS_PER_SHEET} row limit.")
            cells = {cidx: _CellValue(text=val) for cidx, val in enumerate(row, start=1) if val and val.strip()}
            if cells:
                grid[ridx] = cells
        rows, warnings = _extract_rows_from_grid(filename=filename, sheet_name="csv", grid=grid)
        return ImportPreview(
            filename=filename,
            file_hash=file_hash,
            format="csv",
            sheets_scanned=["csv"],
            rows=rows,
            warnings=warnings,
        )

    def _parse_xlsx(self, filename: str, file_hash: str, content: bytes) -> ImportPreview:
        try:
            zf = zipfile.ZipFile(io.BytesIO(content))
        except zipfile.BadZipFile:
            raise SpreadsheetParseError("Invalid XLSX archive.") from None

        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise SpreadsheetParseError("XLSX archive exceeds entry count limit.")
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                raise SpreadsheetParseError("XLSX archive exceeds uncompressed size limit.")
            names = set(zf.namelist())
            if any("vbaProject" in n or "externalLink" in n for n in names):
                raise SpreadsheetParseError("Workbooks with macros or external links are not permitted.")
            if "xl/workbook.xml" not in names:
                raise SpreadsheetParseError("Missing xl/workbook.xml in XLSX archive.")

            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root.findall("m:si", _NS):
                    shared_strings.append("".join(t.text or "" for t in si.iter(f"{{{_NS_MAIN}}}t")))

            wb_rels: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                for rel in ET.fromstring(zf.read("xl/_rels/workbook.xml.rels")):
                    wb_rels[rel.attrib["Id"]] = rel.attrib["Target"]

            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            all_rows: list[ParsedSourceRow] = []
            all_warnings: list[str] = []
            sheets_scanned: list[str] = []

            for sh in wb_root.findall(".//m:sheet", _NS):
                sname = sh.attrib.get("name", "Sheet")
                rid = sh.attrib.get(f"{{{_NS_REL}}}id")
                target = wb_rels.get(rid or "", "")
                if not target:
                    continue
                spath = target if target.startswith("xl/") else f"xl/{target.lstrip('/')}"
                if spath not in names:
                    continue
                sheets_scanned.append(sname)

                rel_targets: dict[str, str] = {}
                rpath = spath.replace("xl/worksheets/", "xl/worksheets/_rels/") + ".rels"
                if rpath in names:
                    for rel in ET.fromstring(zf.read(rpath)):
                        rel_targets[rel.attrib["Id"]] = rel.attrib.get("Target", "")

                sroot = ET.fromstring(zf.read(spath))
                merged_wide = _merge_cells_set(sroot)
                cell_hyperlinks: dict[str, str] = {}
                for hl in sroot.findall(".//m:hyperlink", _NS):
                    ref = hl.attrib.get("ref")
                    hrid = hl.attrib.get(f"{{{_NS_REL}}}id")
                    if ref and hrid and hrid in rel_targets:
                        cell_hyperlinks[ref] = rel_targets[hrid]

                grid: dict[int, dict[int, _CellValue]] = {}
                for row_el in sroot.findall(".//m:sheetData/m:row", _NS):
                    rnum = int(row_el.attrib["r"])
                    if len(grid) >= MAX_ROWS_PER_SHEET:
                        raise SpreadsheetParseError(f"Sheet '{sname}' exceeds {MAX_ROWS_PER_SHEET} row limit.")
                    row_cells: dict[int, _CellValue] = {}
                    for c_el in row_el.findall("m:c", _NS):
                        ref = c_el.attrib["r"]
                        cidx = _col_index(ref)
                        ctype = c_el.attrib.get("t", "")
                        f_el = c_el.find("m:f", _NS)
                        v_el = c_el.find("m:v", _NS)
                        is_el = c_el.find("m:is", _NS)

                        text = ""
                        if ctype == "s" and v_el is not None and v_el.text is not None:
                            idx = int(v_el.text)
                            text = shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
                        elif ctype == "inlineStr" and is_el is not None:
                            text = "".join(t.text or "" for t in is_el.iter(f"{{{_NS_MAIN}}}t"))
                        elif v_el is not None and v_el.text is not None:
                            text = v_el.text

                        hyperlink = cell_hyperlinks.get(ref)
                        dynamic_formula = False
                        formula_ignored = False
                        if f_el is not None and f_el.text:
                            ftext = f_el.text.strip()
                            if m := _STATIC_HYPERLINK_RE.match(ftext):
                                hyperlink = hyperlink or m.group(1)
                            elif _ANY_HYPERLINK_RE.match(ftext):
                                dynamic_formula = True
                            else:
                                formula_ignored = True

                        if text or hyperlink or dynamic_formula:
                            row_cells[cidx] = _CellValue(
                                text=text,
                                hyperlink=hyperlink,
                                dynamic_formula=dynamic_formula,
                                formula_ignored=formula_ignored,
                            )
                    if row_cells:
                        grid[rnum] = row_cells

                sheet_rows, sheet_warnings = _extract_rows_from_grid(
                    filename=filename,
                    sheet_name=sname,
                    grid=grid,
                    start_row_index=len(all_rows) + 1,
                    merged_wide=merged_wide,
                )
                all_rows.extend(sheet_rows)
                all_warnings.extend(sheet_warnings)

        return ImportPreview(
            filename=filename,
            file_hash=file_hash,
            format="xlsx",
            sheets_scanned=sheets_scanned,
            rows=all_rows,
            warnings=all_warnings,
        )
