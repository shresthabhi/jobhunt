"""Runtime settings, read from environment / .env (secrets never live in code)."""

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

# Prefix for Playwright contexts only (avoids 'HeadlessChrome'); the configured user_agent is
# always appended so every request names this tool.
BROWSER_UA_PREFIX = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/{version} Safari/537.36"
)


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
    # Set JOBHUNT_USER_AGENT in .env to your own string (e.g. add a contact URL or email).
    user_agent: str = "jobhunt-personal/0.1 (+personal job-search tool)"
    per_domain_delay_seconds: float = 1.0
    http_timeout_seconds: float = 30.0
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5180", "http://localhost:5173"]
    )
    scheduler_enabled: bool = False  # the daytime scrape queue (config.yaml `schedule`)
    # While the API runs, resume scrape runs that were stopped or crashed (jobhunt/checkpoint.py)
    auto_resume: bool = True

    # Resume parsing (jobhunt/resume). Model is "<provider>:<model>", e.g. google:gemini-3.5-flash
    # or anthropic:claude-sonnet-5-5; switching provider needs only this and that provider's key.
    resume_model: str = "google:gemini-3.5-flash"
    gemini_api_key: SecretStr | None = Field(
        None, validation_alias=AliasChoices("GEMINI_API_KEY", "JOBHUNT_GEMINI_API_KEY")
    )

    # Job matching (jobhunt/matching). The scoring config is read at the start of every run.
    scoring_config_file: Path = REPO_ROOT / "scoring.yaml"
    # Vectors for titles and requirements; safe to delete (rebuilt by re-embedding).
    embeddings_db: Path = REPO_ROOT / "data" / "embeddings.db"
    fastembed_cache: Path = Path.home() / ".cache" / "fastembed"  # the embedding model's files


def browser_user_agent(chromium_version: str) -> str:
    """UA for Playwright contexts: Chrome with the real version, then the configured user_agent."""
    return f"{BROWSER_UA_PREFIX.format(version=chromium_version)} {get_settings().user_agent}"


def respect_robots_txt() -> bool:
    """config.yaml crawl.respect_robots_txt (default true). False = robots.txt is not fetched."""
    return bool((load_user_config().get("crawl") or {}).get("respect_robots_txt", True))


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
