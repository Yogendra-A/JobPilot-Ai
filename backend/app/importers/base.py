"""Extensible parser protocol and preview models for job source imports."""
from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class ParsedSourceRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_index: int
    company_name: str = ""
    company_type: str | None = None
    locations: list[str] = Field(default_factory=list)
    notes: str | None = None
    careers_url: str | None = None
    direct_job_url: str | None = None
    ats_provider: Literal["greenhouse", "lever", "ashby", "custom"] | None = None
    ats_board_token: str | None = None
    recruiter_info: dict[str, Any] = Field(default_factory=dict)
    confidence: Literal["high", "medium", "low"] = "medium"
    duplicate: bool = False
    existing_watchlist_id: int | None = None
    excluded: bool = False
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)


class ImportPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str
    file_hash: str
    format: Literal["xlsx", "csv"]
    sheets_scanned: list[str] = Field(default_factory=list)
    rows: list[ParsedSourceRow] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SourceParser(Protocol):
    """Protocol for deterministic document parsers (XLSX, CSV, future formats)."""

    supported_formats: tuple[str, ...]

    def can_parse(self, filename: str, content: bytes) -> bool: ...

    def parse(self, filename: str, content: bytes) -> ImportPreview: ...
