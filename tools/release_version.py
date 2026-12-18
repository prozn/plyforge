"""The one version that the instance, the worker and the protocol share, and the
releases made of it.

It is written in each package's `pyproject.toml`, and the instance and the worker pin
`plyforge-protocol` to it. The Compose file and its example `.env` name its major
version, the image tag that a pull follows. `bump` sets them all; `check` lists any
that differ from a release tag, or from each other when there is no tag. `tags` and
`previous` read the release tags (`vX.Y.Z`) in git: the image tags a release moves,
and the release the upgrade test starts from.

    python tools/release_version.py bump 1.2.0
    python tools/release_version.py check v1.2.0
    python tools/release_version.py tags 1.2.0
    python tools/release_version.py previous 1.2.0
"""

import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterable

PACKAGES = ("protocol", "server", "worker")
_PIN = re.compile(r'"plyforge-protocol==([^"]*)"')
_VERSION = re.compile(r'(?m)^version = "([^"]*)"$')
# The files that name the major version a deployment follows, and where.
FOLLOWERS = (
    ("compose.yml", re.compile(r"(?<=\$\{PLYFORGE_VERSION:-)[^}]*(?=\})")),
    (".env.example", re.compile(r"(?m)(?<=^PLYFORGE_VERSION=).*$")),
)
_SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


class VersionError(ValueError):
    """A version or tag that isn't `X.Y.Z` or `vX.Y.Z`."""


class Written(NamedTuple):
    """A place the version is written: the file, what it is there, and the version."""

    path: str
    what: str
    version: str


def _written(root: Path) -> list[Written]:
    found = []
    for package in PACKAGES:
        path = f"{package}/pyproject.toml"
        project = tomllib.loads((root / path).read_text())["project"]
        found.append(Written(path, "version is", project["version"]))
        pins = (_PIN.fullmatch(f'"{dependency}"') for dependency in project.get("dependencies", []))
        found.extend(Written(path, "pins plyforge-protocol", pin[1]) for pin in pins if pin)
    return found


def check(root: Path, tag: str | None = None) -> list[str]:
    """What differs from the version of the release `tag` (`vX.Y.Z`), or with no tag
    from the protocol's version. Empty when everything agrees."""
    found = _written(root)
    if tag is None:
        expected = found[0].version
    elif tag.startswith("v") and _SEMVER.match(tag[1:]):
        expected = tag[1:]
    else:
        raise VersionError(f"{tag!r} is not a release tag such as v1.2.0")
    problems = [
        f"{place.path}: {place.what} {place.version}, not {expected}"
        for place in found
        if place.version != expected
    ]
    major = expected.split(".", maxsplit=1)[0]
    for name, pattern in FOLLOWERS:
        match = pattern.search((root / name).read_text())
        if match is None:
            problems.append(f"{name}: names no major version to follow")
        elif match[0] != major:
            problems.append(f"{name}: follows major version {match[0]}, not {major}")
    return problems


def bump(root: Path, version: str) -> None:
    """Set every package's version, the protocol pins and the major version Compose
    follows, to `version` (`X.Y.Z`)."""
    _parse(version)
    for package in PACKAGES:
        path = root / package / "pyproject.toml"
        text = _VERSION.sub(f'version = "{version}"', path.read_text(), count=1)
        path.write_text(_PIN.sub(f'"plyforge-protocol=={version}"', text))
    major = version.split(".", maxsplit=1)[0]
    for name, pattern in FOLLOWERS:
        path = root / name
        path.write_text(pattern.sub(major, path.read_text(), count=1))


def image_tags(version: str, tags: Iterable[str]) -> list[str]:
    """The image tags the release of `version` sets: `X.Y.Z`, and `X.Y` and `X` unless
    a newer release among the git `tags` holds them, so they never move backwards."""
    this = _parse(version)
    released = _releases(tags)
    image = [version]
    if all(other <= this for other in released if other[:2] == this[:2]):
        image.append(f"{this[0]}.{this[1]}")
    if all(other <= this for other in released if other[0] == this[0]):
        image.append(str(this[0]))
    return image


def previous_release(version: str, tags: Iterable[str]) -> str | None:
    """The newest release among the git `tags` older than `version`, if any."""
    this = _parse(version)
    earlier = [other for other in _releases(tags) if other < this]
    return ".".join(map(str, max(earlier))) if earlier else None


def _parse(version: str) -> tuple[int, int, int]:
    if not (match := _SEMVER.match(version)):
        raise VersionError(f"{version!r} is not a version such as 1.2.0")
    return int(match[1]), int(match[2]), int(match[3])


def _releases(tags: Iterable[str]) -> list[tuple[int, int, int]]:
    """The versions of the release tags among `tags`, `vX.Y.Z`; others are ignored."""
    return [_parse(tag[1:]) for tag in tags if tag.startswith("v") and _SEMVER.match(tag[1:])]


def _git_tags(root: Path) -> list[str]:
    command = ["git", "-C", str(root), "tag", "--list", "v*"]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.split()  # noqa: S603  # git, with fixed arguments


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[1]
    match argv:
        case ["bump", version]:
            bump(root, version)
            print(f"Set every version to {version}; run `uv lock` and commit.")
        case ["check", *tag] if len(tag) <= 1:
            problems = check(root, *tag)
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1 if problems else 0
        case ["tags", version]:
            print(" ".join(image_tags(version, _git_tags(root))))
        case ["previous", version]:
            print(previous_release(version, _git_tags(root)) or "")
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except VersionError as error:
        sys.exit(str(error))
