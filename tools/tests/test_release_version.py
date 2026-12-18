"""The release's version check and bump, on a copy of the workspace's package files."""

import shutil
from pathlib import Path

import pytest
import release_version

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """A copy of the files that carry the version: the packages' pyproject files, and
    the Compose file and its example .env, which name the major version to follow."""
    for package in ("protocol", "server", "worker"):
        (tmp_path / package).mkdir()
        shutil.copy(ROOT / package / "pyproject.toml", tmp_path / package / "pyproject.toml")
    for name in ("compose.yml", ".env.example"):
        shutil.copy(ROOT / name, tmp_path / name)
    return tmp_path


def test_a_tag_for_another_version_fails_the_check(workspace: Path) -> None:
    release_version.bump(workspace, "1.2.3")

    assert release_version.check(workspace, "v1.2.3") == []
    assert release_version.check(workspace, "v1.2.4") == [
        "protocol/pyproject.toml: version is 1.2.3, not 1.2.4",
        "server/pyproject.toml: version is 1.2.3, not 1.2.4",
        "server/pyproject.toml: pins plyforge-protocol 1.2.3, not 1.2.4",
        "worker/pyproject.toml: version is 1.2.3, not 1.2.4",
        "worker/pyproject.toml: pins plyforge-protocol 1.2.3, not 1.2.4",
    ]


def test_compose_follows_the_releases_major_version(workspace: Path) -> None:
    """Pulls then bring minor and patch releases, never a new major."""
    release_version.bump(workspace, "2.0.0")

    assert release_version.check(workspace, "v2.0.0") == []
    assert "${PLYFORGE_VERSION:-2}" in (workspace / "compose.yml").read_text()
    assert "\nPLYFORGE_VERSION=2\n" in (workspace / ".env.example").read_text()
    assert release_version.check(workspace, "v3.0.0")[-2:] == [
        "compose.yml: follows major version 2, not 3",
        ".env.example: follows major version 2, not 3",
    ]


def test_without_a_tag_the_check_finds_a_pin_left_behind(workspace: Path) -> None:
    """What CI checks on every change, between releases."""
    release_version.bump(workspace, "2.0.0")
    worker = workspace / "worker" / "pyproject.toml"
    worker.write_text(
        worker.read_text().replace("plyforge-protocol==2.0.0", "plyforge-protocol==1.9.0")
    )

    assert release_version.check(workspace) == [
        "worker/pyproject.toml: pins plyforge-protocol 1.9.0, not 2.0.0"
    ]


@pytest.mark.parametrize("version", ["1.2", "v1.2.3", "1.2.3rc1", "01.2.3"])
def test_bump_takes_only_a_plain_version(workspace: Path, version: str) -> None:
    with pytest.raises(release_version.VersionError):
        release_version.bump(workspace, version)


@pytest.mark.parametrize("tag", ["1.2.3", "v1.2", "release-1.2.3"])
def test_check_takes_only_a_release_tag(workspace: Path, tag: str) -> None:
    with pytest.raises(release_version.VersionError):
        release_version.check(workspace, tag)


RELEASED = ["v1.0.0", "v1.0.1", "v1.1.0", "v2.0.0", "not-a-release", "v2.1.0-rc1"]


@pytest.mark.parametrize(
    ("version", "tags"),
    [
        ("2.1.0", ["2.1.0", "2.1", "2"]),
        ("1.1.1", ["1.1.1", "1.1", "1"]),
        # A patch to an older minor moves no tag that a newer release holds.
        ("1.0.2", ["1.0.2", "1.0"]),
        ("1.0.0", ["1.0.0"]),
    ],
)
def test_floating_tags_move_only_forwards(version: str, tags: list[str]) -> None:
    assert release_version.image_tags(version, [*RELEASED, f"v{version}"]) == tags


@pytest.mark.parametrize(
    ("version", "previous"),
    [("2.1.0", "2.0.0"), ("1.0.2", "1.0.1"), ("1.0.0", None), ("0.9.0", None)],
)
def test_the_upgrade_test_starts_from_the_newest_earlier_release(
    version: str, previous: str | None
) -> None:
    assert release_version.previous_release(version, RELEASED) == previous
