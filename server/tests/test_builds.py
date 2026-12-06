"""How a Build profile builds: the make variable names and make targets it accepts, and
how snapshots taken before Build profiles had a network make variable or make targets
read. That a test keeps
building as its profile said when it was created shows through its Batches, in
`test_engines.py`."""

from typing import TYPE_CHECKING

import pytest
from pydantic import TypeAdapter, ValidationError

from plyforge.builds import BuildSnapshot
from plyforge_protocol import MakeTarget, MakeVariable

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


MAKE_TARGET = TypeAdapter(MakeTarget)


@pytest.mark.parametrize("word", ["profile-build", "all", "_x", "9", "a.b+c-d_e", "T" * 64])
def test_a_make_target_is_a_word_make_reads_as_a_target(word: str) -> None:
    assert MAKE_TARGET.validate_python(word) == word


@pytest.mark.parametrize(
    "word",
    [
        "",  # empty
        "-f",  # read as an option
        "-",
        "EXE=x",  # read as a variable
        "src/all",  # a path
        "profile build",  # whitespace
        "build\tall",
        "all\n",  # a control character
        "a;b",  # shell metacharacters
        "$(x)",
        ".hidden",  # starts with neither a letter, digit nor underscore
        "T" * 65,  # too long
    ],
)
def test_a_make_target_is_refused_when_make_would_read_it_as_something_else(word: str) -> None:
    with pytest.raises(ValidationError):
        MAKE_TARGET.validate_python(word)


def test_a_snapshot_from_before_make_targets_reads_as_no_targets() -> None:
    assert BuildSnapshot.stored(LEGACY_SNAPSHOT).make_targets == ()
