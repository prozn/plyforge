"""How one side of a test builds, as its Build profile said when the test was created.

A test keeps this snapshot, so editing a Build profile later changes only the tests
created after the edit.
"""

from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, JsonValue

from plyforge_protocol import (
    DEFAULT_NETWORK_MAKE_VARIABLE,
    AcceptedCompiler,
    CpuFlag,
    MakeVariable,
    OperatingSystem,
)

if TYPE_CHECKING:
    from plyforge import models


class BuildSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    # Where `make` runs, relative to the repository root, the make targets it builds
    # and the make variables it sets. Tests created before Build profiles had targets
    # read as none, building make's default target.
    build_dir: str
    make_targets: tuple[str, ...] = ()
    make_variables: tuple[str, ...]
    # The `make` variable a worker sets to the Network's path; None for an engine that
    # bundles or downloads its own. Tests created before Build profiles had one read as
    # `EVALFILE`.
    network_make_variable: MakeVariable | None = DEFAULT_NETWORK_MAKE_VARIABLE
    # Accepted in order of preference; a worker builds with the first it has.
    compilers: tuple[AcceptedCompiler, ...]
    cpu_flags: frozenset[CpuFlag]
    # Empty allows any.
    oses: frozenset[OperatingSystem]

    @classmethod
    def of(cls, profile: models.BuildProfile) -> BuildSnapshot:
        """The profile's build settings as they are now."""
        return cls.model_validate(
            {
                "build_dir": profile.build_dir,
                "make_targets": profile.make_targets,
                "make_variables": profile.make_variables,
                "network_make_variable": profile.network_make_variable,
                "compilers": profile.compilers,
                "cpu_flags": profile.cpu_flags,
                "oses": profile.oses,
            }
        )

    @classmethod
    def stored(cls, value: dict[str, JsonValue]) -> BuildSnapshot:
        """A snapshot as a test stores it."""
        return cls.model_validate(value)

    def to_stored(self) -> dict[str, JsonValue]:
        return self.model_dump(mode="json")
