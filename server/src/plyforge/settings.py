from pathlib import Path

from pydantic import AnyHttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Deployment configuration loaded from PLYFORGE_* environment variables.

    Instance settings edited in the UI live in the database instead.
    """

    model_config = SettingsConfigDict(env_prefix="PLYFORGE_")

    # Public base URL for setup/reset links, GitHub callbacks and webhook links.
    # Its scheme also determines whether browser cookies are Secure.
    url: AnyHttpUrl
    # PostgreSQL connection URL; plain postgres URLs are normalized to psycopg below.
    database_url: str = "postgresql+psycopg://plyforge:plyforge@db:5432/plyforge"
    # Directory containing the built SPA; None disables SPA serving.
    web_dir: Path | None = None
    # HTTP listen address and port, separate from the public URL.
    host: str = "0.0.0.0"  # noqa: S104  # the app listens inside its container
    port: int = 8000
    # Comma-separated proxy IPs/networks allowed to supply forwarded headers.
    # Empty trusts nobody, including loopback. Prefer exact proxy addresses over *.
    trusted_proxies: str = ""
    # Maximum startup wait for Postgres to answer before running migrations, in seconds.
    database_wait_seconds: float = 60.0
    # Persistent Engine repository mirrors, Networks, Books, Saved PGNs and Training data.
    data_dir: Path = Path("/data")
    # Where `pg_dump` and `pg_restore` are, for the dump before migrations and for
    # `plyforge backup`/`restore`; None finds them on PATH.
    pg_bin_dir: Path | None = None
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
