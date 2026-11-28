"""Runtime settings, read from environment / .env (secrets never live in code)."""

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", REPO_ROOT / "backend" / ".env"),
        env_prefix="JOBHUNT_",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{REPO_ROOT / 'data' / 'jobhunt.db'}"
    data_dir: Path = REPO_ROOT / "data"
    input_csv: Path = REPO_ROOT / "data" / "input" / "companies.csv"
    config_file: Path = REPO_ROOT / "config.yaml"
    user_agent: str = "jobhunt-personal/0.1 (+personal job-search tool)"
    per_domain_delay_seconds: float = 1.0
    http_timeout_seconds: float = 30.0
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5180", "http://localhost:5173"])
    scheduler_enabled: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_user_config(path: Path | None = None) -> dict:
    """User filters + schedule from config.yaml (editable without touching code)."""
    path = path or get_settings().config_file
    if not path.exists():
        return {}
    with path.open() as f:
        return yaml.safe_load(f) or {}
