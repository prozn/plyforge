"""How a Build profile builds: the make variable names it accepts, and how a snapshot
taken before Build profiles had a network make variable reads. That a test keeps
building as its profile said when it was created shows through its Batches, in
`test_engines.py`."""

from typing import TYPE_CHECKING

import pytest
from pydantic import TypeAdapter, ValidationError

from plyforge.builds import BuildSnapshot
from plyforge_protocol import MakeVariable

if TYPE_CHECKING:
    from pydantic import JsonValue

# A snapshot as tests created before Build profiles had a network make variable stored it.
LEGACY_SNAPSHOT: dict[str, JsonValue] = {
    "build_dir": "src",
    "make_variables": ["TUNE=1"],
    "compilers": [{"compiler": "gcc", "min_version": None}],
    "cpu_flags": [],
    "oses": [],
}


MAKE_VARIABLE = TypeAdapter(MakeVariable)


@pytest.mark.parametrize("name", ["EVALFILE", "NNUE_FILE", "_eval2", "E" * 64])
def test_a_make_variable_is_a_make_name(name: str) -> None:
    assert MAKE_VARIABLE.validate_python(name) == name


@pytest.mark.parametrize(
    "name",
    [
        "",  # empty
        "EVALFILE=nn.bin",  # a value, not a name
        "1EVAL",  # starts with a digit
        "EVAL FILE",  # whitespace
        "EVAL-FILE",  # not a make-safe character
        "E" * 65,  # too long to store
        "EXE",  # set by the worker
        "CC",
        "CXX",
    ],
)
def test_a_make_variable_is_refused_when_invalid_or_the_workers_own(name: str) -> None:
    with pytest.raises(ValidationError):
        MAKE_VARIABLE.validate_python(name)


def test_a_snapshot_from_before_network_make_variables_reads_as_evalfile() -> None:
    assert BuildSnapshot.stored(LEGACY_SNAPSHOT).network_make_variable == "EVALFILE"
