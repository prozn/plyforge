"""The worker's first run creates and saves its config; later runs reuse it."""

import json
import secrets
import stat
import sys
from typing import TYPE_CHECKING

import pytest

from plyforge_protocol import WORKER_TOKEN_PREFIX
from plyforge_worker.config import ConfigError, load_or_create

if TYPE_CHECKING:
    from pathlib import Path

URL = "https://plyforge.example"
OWNER_ONLY = 0o600


def new_token() -> str:
    return WORKER_TOKEN_PREFIX + secrets.token_urlsafe()


def test_the_first_run_creates_a_worker_id_and_saves_the_config(tmp_path: Path) -> None:
    token = new_token()

    config = load_or_create(tmp_path, url=URL, token=token)

    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved["url"] == URL
    assert saved["token"] == token
    assert saved["worker_id"] == str(config.worker_id)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows has no owner-only mode bits: the user profile's ACL protects the home",
)
def test_only_the_owner_may_read_the_saved_config(tmp_path: Path) -> None:
    """It holds the worker token."""
    load_or_create(tmp_path, url=URL, token=new_token())

    assert stat.S_IMODE((tmp_path / "config.json").stat().st_mode) == OWNER_ONLY


def test_later_runs_keep_the_worker_id_and_need_no_arguments(tmp_path: Path) -> None:
    first = load_or_create(tmp_path, url=URL, token=new_token())

    again = load_or_create(tmp_path)

    assert again == first


def test_a_new_token_replaces_the_saved_one_and_keeps_the_worker_id(tmp_path: Path) -> None:
    first = load_or_create(tmp_path, url=URL, token=new_token())
    replacement = new_token()

    again = load_or_create(tmp_path, token=replacement)

    assert again.token == replacement
    assert again.worker_id == first.worker_id
    assert load_or_create(tmp_path).token == replacement


def test_the_first_run_needs_a_url_and_a_token(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_or_create(tmp_path, url=URL)


def test_auto_update_is_on_until_a_run_turns_it_off_and_stays_off(tmp_path: Path) -> None:
    first = load_or_create(tmp_path, url=URL, token=new_token())
    off = load_or_create(tmp_path, auto_update=False)

    again = load_or_create(tmp_path)
    back_on = load_or_create(tmp_path, auto_update=True)

    assert (first.auto_update, off.auto_update, again.auto_update) == (True, False, False)
    assert back_on.auto_update
