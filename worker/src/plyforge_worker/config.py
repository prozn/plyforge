"""The worker's saved config: the instance it works for, its token, its own UUID and
whether it updates itself."""

import json
import os
import socket
import uuid
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

CONFIG_FILE = "config.json"


class ConfigError(Exception):
    """The worker can't start with the config it was given."""


class WorkerConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    token: str
    # Created on the first run and kept, so the instance knows this machine again.
    worker_id: uuid.UUID
    name: str = Field(default_factory=socket.gethostname)
    # Whether it relaunches as the instance's version when that differs from its own.
    auto_update: bool = True


def default_home() -> Path:
    """Where the config and caches live: `PLYFORGE_WORKER_HOME` or `~/.plyforge-worker`."""
    if home := os.environ.get("PLYFORGE_WORKER_HOME"):
        return Path(home)
    return Path.home() / ".plyforge-worker"


def load_or_create(
    home: Path,
    *,
    url: str | None = None,
    token: str | None = None,
    name: str | None = None,
    auto_update: bool | None = None,
) -> WorkerConfig:
    """Load the saved config, applying any values given, or create it on the first run.

    The first run needs a URL and a token, and creates the worker's UUID. The
    result is saved, so later runs need no arguments.
    """
    path = home / CONFIG_FILE
    saved = json.loads(path.read_text()) if path.exists() else {}
    given = {"url": url, "token": token, "name": name, "auto_update": auto_update}
    values = {**saved, **{k: v for k, v in given.items() if v is not None}}
    if "url" not in values or "token" not in values:
        raise ConfigError("The first run needs --url and --token.")
    values.setdefault("worker_id", str(uuid.uuid4()))
    config = WorkerConfig.model_validate(values)
    home.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(config.model_dump_json(indent=2) + "\n")
    temporary.chmod(0o600)  # it holds the worker token
    temporary.replace(path)
    return config
