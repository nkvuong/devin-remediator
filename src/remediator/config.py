from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    devin_api_key: str = ""
    devin_api_base: str = "https://api.devin.ai"
    devin_org_id: str = ""

    github_token: str = ""
    github_webhook_secret: str = ""
    superset_fork: str = "your-org/superset"
    superset_default_branch: str = "main"

    simulate: bool = False
    poll_interval_seconds: int = 15
    session_timeout_seconds: int = 1800
    db_path: str = "/data/remediator.db"
    web_port: int = 8000

    @property
    def sessions_url(self) -> str:
        return f"{self.devin_api_base}/v3/organizations/{self.devin_org_id}/sessions"

    def session_url(self, session_id: str) -> str:
        return f"{self.sessions_url}/{session_id}"

    def session_messages_url(self, session_id: str) -> str:
        return f"{self.session_url(session_id)}/messages"


settings = Settings()
