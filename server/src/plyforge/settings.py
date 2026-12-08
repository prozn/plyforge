from pathlib import Path

from pydantic import AnyHttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """What the instance needs before the database is reachable.

    Every other setting lives in the database and is edited in the UI.
    """

    model_config = SettingsConfigDict(env_prefix="PLYFORGE_")

    # The public URL people open, used for links the instance prints.
    url: AnyHttpUrl
    database_url: str = "postgresql+psycopg://plyforge:plyforge@db:5432/plyforge"
    # The built SPA; None serves only the API.
    web_dir: Path | None = None
    host: str = "0.0.0.0"  # noqa: S104  # the app listens inside its container
    port: int = 8000
    # Comma-separated proxy IPs/networks allowed to supply forwarded headers.
    # Empty trusts nobody, including loopback; never infer trust from the environment.
    trusted_proxies: str = ""
    database_wait_seconds: float = 60.0
    # Repo mirrors and, later, Networks, Books and PGNs.
    data_dir: Path = Path("/data")
    # Whether Engines may be registered from `file://` URLs on the instance's own
    # disk. Off by default: it would let any member read local repositories.
    allow_file_repos: bool = False

    @field_validator("database_url")
    @classmethod
    def _use_psycopg(cls, value: str) -> str:
        """Accept a plain `postgresql://` URL and pick the psycopg 3 driver for it."""
        for prefix in ("postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value.removeprefix(prefix)
        return value

    @property
    def public_url(self) -> str:
        return str(self.url).rstrip("/")

    @property
    def https(self) -> bool:
        return self.url.scheme == "https"
