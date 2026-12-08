from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def normalize_db_url(url: str) -> str:
    """Hosts hand out plain postgres:// URLs; SQLAlchemy needs the psycopg 3 driver named."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"
    # The API connects as the restricted `app_user` role (row-level security applies).
    database_url: str = "postgresql+psycopg://app_user:app_password@localhost:5432/shelfwise"

    session_ttl_hours: int = 12
    cookie_secure: bool = False  # True in production (HTTPS only)
    cors_origins: list[str] = ["http://localhost:5173"]

    login_max_failures: int = 5
    login_window_seconds: int = 15 * 60

    # Self-service sign-up: each sign-up gets its own workspace (tenant) with sample data.
    signup_enabled: bool = True
    signups_per_ip_per_hour: int = 5

    # Planning agent. The first provider with a key wins; with neither, it runs rule-based.
    anthropic_api_key: str | None = None
    agent_model: str = "claude-opus-5-5"
    gemini_api_key: str | None = None  # Google AI Studio key: has a free tier
    gemini_model: str = "gemini-3.5-flash-lite"
    agent_max_turns: int = 12
    # AI-powered runs per workspace per day (0 = unlimited). Protects free-tier quotas and
    # spend; once reached, runs fall back to the rule-based planner.
    agent_daily_ai_runs: int = 5

    # When set, the API also serves the built frontend from this folder (single-container deploy).
    static_dir: str | None = None

    @field_validator("database_url")
    @classmethod
    def _driver(cls, v: str) -> str:
        return normalize_db_url(v)

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def ai_provider(self) -> tuple[str, str] | None:
        """(provider, model) for LLM runs, or None for rule-based only."""
        if self.anthropic_api_key:
            return "anthropic", self.agent_model
        if self.gemini_api_key:
            return "gemini", self.gemini_model
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()
