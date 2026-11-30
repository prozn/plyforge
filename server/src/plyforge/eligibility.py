"""Which workers may play a test: the requirements its Build profiles and settings set,
and which of them a worker's Capabilities fail. Pure functions, no database."""

import enum
from dataclasses import dataclass
from typing import TYPE_CHECKING

from plyforge_protocol import (
    AcceptedCompiler,
    Capabilities,
    Compiler,
    CpuFlag,
    OperatingSystem,
    choose_compiler,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from plyforge import models

# Every build clones the engine and runs make, whatever the compiler.
BUILD_TOOLS = ("git", "make")
_COMPILERS = frozenset(compiler.value for compiler in Compiler)


class Requirement(enum.StrEnum):
    """A kind of requirement a worker can fail."""

    TOOLS = "tools"
    COMPILER = "compiler"
    CPU_FLAGS = "cpu_flags"
    OS = "os"
    THREADS = "threads"
    SYZYGY = "syzygy"


@dataclass(frozen=True)
class Unmet:
    """A requirement a worker fails, and how, in a sentence."""

    requirement: Requirement
    detail: str


@dataclass(frozen=True)
class ProfileNeeds:
    """What one Build profile needs of a worker."""

    compilers: tuple[AcceptedCompiler, ...]
    cpu_flags: frozenset[CpuFlag]
    # Empty allows any.
    oses: frozenset[OperatingSystem]

    @classmethod
    def of(cls, profile: models.BuildProfile) -> ProfileNeeds:
        return cls(
            compilers=tuple(AcceptedCompiler.model_validate(c) for c in profile.compilers),
            cpu_flags=frozenset(CpuFlag(flag) for flag in profile.cpu_flags),
            oses=frozenset(OperatingSystem(os) for os in profile.oses),
        )


@dataclass(frozen=True)
class Requirements:
    """What a test needs of a worker: both sides' profiles, the threads one game takes and
    the Syzygy tables it adjudicates with."""

    profiles: tuple[ProfileNeeds, ...]
    threads: int
    syzygy: int | None

    @classmethod
    def build(
        cls,
        profiles: Iterable[models.BuildProfile],
        threads: Iterable[int],
        syzygy: int | None,
    ) -> Requirements:
        needs = tuple(dict.fromkeys(ProfileNeeds.of(profile) for profile in profiles))
        return cls(profiles=needs, threads=max(threads), syzygy=syzygy)

    @classmethod
    def of_test(cls, test: models.Test) -> Requirements:
        return cls.build(
            [test.dev_profile, test.base_profile],
            [test.dev_threads, test.base_threads],
            test.syzygy,
        )


def _and(words: Sequence[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _wanted(compiler: AcceptedCompiler) -> str:
    if compiler.min_version is None:
        return compiler.compiler.value
    return f"{compiler.compiler.value} {compiler.min_version} or newer"


def _compilers_of(capabilities: Capabilities) -> str:
    found = [
        f"{name} {version}" for name, version in capabilities.tools.items() if name in _COMPILERS
    ]
    return _and(found) if found else "none"


def unmet(capabilities: Capabilities, requirements: Requirements) -> list[Unmet]:
    """Every requirement the worker fails; empty when it may play the test."""
    found: list[Unmet] = []
    missing = [tool for tool in BUILD_TOOLS if tool not in capabilities.tools]
    if missing:
        found.append(Unmet(Requirement.TOOLS, f"Lacks {_and(missing)}."))
    for profile in requirements.profiles:
        if choose_compiler(profile.compilers, capabilities.tools) is None:
            wanted = " or ".join(_wanted(c) for c in profile.compilers)
            found.append(
                Unmet(
                    Requirement.COMPILER,
                    f"Has no {wanted}; it has {_compilers_of(capabilities)}.",
                )
            )
    needed = frozenset().union(*(p.cpu_flags for p in requirements.profiles))
    lacking = sorted(needed - set(capabilities.cpu_flags), key=list(CpuFlag).index)
    if lacking:
        noun = "flag" if len(lacking) == 1 else "flags"
        found.append(
            Unmet(
                Requirement.CPU_FLAGS, f"Lacks the CPU {noun} {_and([f.value for f in lacking])}."
            )
        )
    for profile in requirements.profiles:
        if profile.oses and capabilities.os not in profile.oses:
            allowed = _and(sorted(os.value for os in profile.oses))
            found.append(
                Unmet(
                    Requirement.OS,
                    f"Runs {capabilities.os.value}; the Build profile allows {allowed}.",
                )
            )
    if capabilities.threads < requirements.threads:
        found.append(
            Unmet(
                Requirement.THREADS,
                f"Plays on {capabilities.threads} threads; one game takes {requirements.threads}.",
            )
        )
    if requirements.syzygy is not None and (capabilities.syzygy or 0) < requirements.syzygy:
        has = (
            "no Syzygy tables"
            if capabilities.syzygy is None
            else f"{capabilities.syzygy}-piece Syzygy tables"
        )
        found.append(
            Unmet(
                Requirement.SYZYGY,
                f"Has {has}; the test needs {requirements.syzygy}-piece ones.",
            )
        )
    return found


def concurrency(capabilities: Capabilities, requirements: Requirements) -> int:
    """Games the worker plays at once: its threads over the threads one game takes."""
    return capabilities.threads // requirements.threads
