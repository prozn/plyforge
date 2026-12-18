"""The one version that the instance, the worker and the protocol share.

It is written in each package's `pyproject.toml`, and the instance and the worker pin
`plyforge-protocol` to it. The Compose file and its example `.env` name its major
version, the image tag that a pull follows. `bump` sets them all; `check` lists any
that differ from a release tag, or from each other when there is no tag.

    python tools/release_version.py bump 1.2.0
    python tools/release_version.py check v1.2.0
"""

import re
import sys
import tomllib
from pathlib import Path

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


def _versions(root: Path) -> list[tuple[str, str, str]]:
    """Each place a version is written: the file, what it is and the version there."""
    found = []
    for package in PACKAGES:
        path = f"{package}/pyproject.toml"
        project = tomllib.loads((root / path).read_text())["project"]
        found.append((path, "version is", project["version"]))
        pins = (_PIN.fullmatch(f'"{dependency}"') for dependency in project.get("dependencies", []))
        found.extend((path, "pins plyforge-protocol", pin[1]) for pin in pins if pin)
    return found


def check(root: Path, tag: str | None = None) -> list[str]:
    """What differs from the version of the release `tag` (`vX.Y.Z`), or with no tag
    from the protocol's version. Empty when everything agrees."""
    found = _versions(root)
    if tag is None:
        expected = found[0][2]
    elif tag.startswith("v") and _SEMVER.match(tag[1:]):
        expected = tag[1:]
    else:
        raise VersionError(f"{tag!r} is not a release tag such as v1.2.0")
    problems = [
        f"{path}: {what} {version}, not {expected}"
        for path, what, version in found
        if version != expected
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
    """Set every package's version, and the protocol pins, to `version` (`X.Y.Z`)."""
    if not _SEMVER.match(version):
        raise VersionError(f"{version!r} is not a version such as 1.2.0")
    for package in PACKAGES:
        path = root / package / "pyproject.toml"
        text = _VERSION.sub(f'version = "{version}"', path.read_text(), count=1)
        path.write_text(_PIN.sub(f'"plyforge-protocol=={version}"', text))
    major = version.split(".", maxsplit=1)[0]
    for name, pattern in FOLLOWERS:
        path = root / name
        path.write_text(pattern.sub(major, path.read_text(), count=1))


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[1]
    match argv:
        case ["bump", version]:
            bump(root, version)
            print(f"Set every version to {version}; run `uv lock` and commit.")
            return 0
        case ["check", *tag] if len(tag) <= 1:
            problems = check(root, *tag)
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1 if problems else 0
        case _:
            print("usage: release_version.py bump X.Y.Z | check [vX.Y.Z]", file=sys.stderr)
            return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except VersionError as error:
        sys.exit(str(error))
