from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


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

    anthropic_api_key: str | None = None
    agent_model: str = "claude-opus-5-5"
    agent_max_turns: int = 12

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
