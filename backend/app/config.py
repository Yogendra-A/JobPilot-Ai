from typing import Literal
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    app_name: str = "JobPilot AI"
    environment: str = "development"
    freehire_mcp_url: str = "https://freehire.me/api/v1/mcp"
    freehire_token: str | None = Field(default=None, repr=False)
    freehire_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    freehire_max_retries: int = Field(default=2, ge=0, le=5)
    freehire_search_days: Literal[3, 7, 14, 30] = 3
    freehire_callback_port: int = Field(default=8765, ge=1024, le=65535)
    freehire_allow_rest_fallback: bool = False
    live_tests_enabled: bool = False

    @field_validator("freehire_search_days", mode="before")
    @classmethod
    def parse_search_days(cls, value: object) -> object:
        return int(value) if isinstance(value, str) and value.isascii() and value.isdecimal() else value

    @property
    def freehire_grant_path(self) -> Path:
        return self.data_dir / "freehire-auth" / "oauth.dpapi"

    @property
    def data_dir(self) -> Path:
        return PROJECT_ROOT / "data"


@lru_cache
def get_settings() -> Settings:
    return Settings()




