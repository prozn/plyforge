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
    SyzygyPieces,
    choose_compiler,
    in_list_order,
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
    PINS = "pins"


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
    """What a test needs of a worker: both sides' Engines, which a pinned worker must be
    pinned to, both sides' profiles, the threads one game takes and the Syzygy tables it
    adjudicates with."""

    engines: frozenset[str]
    profiles: tuple[ProfileNeeds, ...]
    threads: int
    syzygy: SyzygyPieces | None

    @classmethod
    def build(
        cls,
        engines: Iterable[models.Engine],
        profiles: Iterable[models.BuildProfile],
        threads: Iterable[int],
        syzygy: SyzygyPieces | None,
    ) -> Requirements:
        needs = tuple(dict.fromkeys(ProfileNeeds.of(profile) for profile in profiles))
        return cls(
            engines=frozenset(engine.slug for engine in engines),
            profiles=needs,
            threads=max(threads),
            syzygy=syzygy,
        )

    @classmethod
    def of_test(cls, test: models.Test) -> Requirements:
        return cls.build(
            [test.dev_engine, test.base_engine],
            [test.dev_profile, test.base_profile],
            [test.dev_threads, test.base_threads],
            test.syzygy,
        )


def pins_of(worker: models.Worker) -> frozenset[str]:
    """The slugs of the Engines an admin pinned the worker to; empty for none."""
    return frozenset(engine.slug for engine in worker.pinned_engines)


def _join_words(words: Sequence[str]) -> str:
    """Words as a list in a sentence, such as `git, make and gcc`."""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _flags_text(flags: Iterable[CpuFlag]) -> str:
    ordered = in_list_order(flags)
    noun = "flag" if len(ordered) == 1 else "flags"
    return f"the CPU {noun} {_join_words([flag.value for flag in ordered])}"


def _compilers_of(capabilities: Capabilities) -> str:
    present = [
        f"{name} {version}" for name, version in capabilities.tools.items() if name in _COMPILERS
    ]
    return _join_words(present) if present else "none"


def _usable(compiler: AcceptedCompiler, capabilities: Capabilities) -> bool:
    """Whether the worker has the compiler, new enough, whatever flags it sees."""
    return choose_compiler([compiler], capabilities) is not None


def _flags_unmet(profile: ProfileNeeds, capabilities: Capabilities) -> Unmet | None:
    """How the worker fails the profile's CPU flags, if it does: the CPU lacks them, or
    the compiler it would build with doesn't know them."""
    seen_anywhere = frozenset().union(*map(frozenset, capabilities.cpu_flags.values()))
    usable = [c for c in profile.compilers if _usable(c, capabilities)]
    if not usable:  # no compiler to judge by; the machine may still lack the flags
        lacking = profile.cpu_flags - seen_anywhere
        return Unmet(Requirement.CPU_FLAGS, f"Lacks {_flags_text(lacking)}.") if lacking else None
    if choose_compiler(profile.compilers, capabilities, profile.cpu_flags) is not None:
        return None
    first = usable[0].compiler
    lacking = profile.cpu_flags - set(capabilities.cpu_flags.get(first, ()))
    if lacking <= seen_anywhere:
        version = capabilities.tools[first]
        return Unmet(
            Requirement.CPU_FLAGS,
            f"{first.value} {version} doesn't know {_flags_text(lacking)}.",
        )
    return Unmet(Requirement.CPU_FLAGS, f"Lacks {_flags_text(lacking - seen_anywhere)}.")


def unmet(
    capabilities: Capabilities, requirements: Requirements, pins: frozenset[str]
) -> list[Unmet]:
    """Every requirement the worker, with its Capabilities and the Engines it is pinned
    to (none for any), fails; empty when it may play the test."""
    failures: list[Unmet] = []
    if pins and not requirements.engines <= pins:
        failures.append(Unmet(Requirement.PINS, f"Pinned to {_join_words(sorted(pins))}."))
    missing = [tool for tool in BUILD_TOOLS if tool not in capabilities.tools]
    if missing:
        failures.append(Unmet(Requirement.TOOLS, f"Lacks {_join_words(missing)}."))
    for profile in requirements.profiles:
        if not any(_usable(c, capabilities) for c in profile.compilers):
            wanted = " or ".join(str(c) for c in profile.compilers)
            failures.append(
                Unmet(
                    Requirement.COMPILER,
                    f"Has no {wanted}; it has {_compilers_of(capabilities)}.",
                )
            )
    for profile in requirements.profiles:
        flags = _flags_unmet(profile, capabilities)
        if flags is not None and flags not in failures:
            failures.append(flags)
    for profile in requirements.profiles:
        if profile.oses and capabilities.os not in profile.oses:
            allowed = _join_words(sorted(os.value for os in profile.oses))
            failures.append(
                Unmet(
                    Requirement.OS,
                    f"Runs {capabilities.os.value}; the Build profile allows {allowed}.",
                )
            )
    if capabilities.threads < requirements.threads:
        failures.append(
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
        failures.append(
            Unmet(
                Requirement.SYZYGY,
                f"Has {has}; the test needs {requirements.syzygy}-piece ones.",
            )
        )
    return failures


def concurrency(capabilities: Capabilities, requirements: Requirements) -> int:
    """Games the worker plays at once: its threads over the threads one game takes."""
    return capabilities.threads // requirements.threads
