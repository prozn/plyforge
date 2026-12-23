"""How an Engine's own datagen is run: its command template and its extra arguments.

Both are split into words as a POSIX shell would, but no shell runs them. The template's
first word is `{exe}`, the engine a worker built, and `{games}`, `{out}` and `{seed}` stand
for the games of one Chunk, the file to write them to and the Chunk's seed, an unsigned
64-bit number. The word `{extra}` becomes the extra arguments, any number of words. So
`{exe} datagen 1 {games} {out} --seed {seed} {extra}`.
"""

import re
import shlex
from typing import TYPE_CHECKING, Annotated

from pydantic import AfterValidator, Field

if TYPE_CHECKING:
    from pathlib import PurePath

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_EXE = "{exe}"
_EXTRA = "{extra}"
_NEEDED = (_EXE, "{games}", "{out}", "{seed}", _EXTRA)
_MAX_LENGTH = 1000
# The most games a Chunk may hold.
MAX_GAMES_PER_CHUNK = 10_000


def _words(text: str) -> list[str]:
    if any(ord(char) < ord(" ") for char in text):
        raise ValueError("must be one line, without control characters")
    try:
        return shlex.split(text)
    except ValueError as error:
        raise ValueError("has a quote or escape that never ends") from error


def _valid_command(text: str) -> str:
    words = _words(text)
    used = {placeholder for word in words for placeholder in _PLACEHOLDER.findall(word)}
    if unknown := sorted(used - set(_NEEDED)):
        raise ValueError(f"{unknown[0]} is not a placeholder: use {', '.join(_NEEDED)}")
    if missing := [placeholder for placeholder in _NEEDED if placeholder not in used]:
        raise ValueError(f"must use {missing[0]}")
    if words[0] != _EXE:
        raise ValueError(f"must start with {_EXE}")
    if _EXTRA not in words:
        raise ValueError(f"{_EXTRA} must be a word of its own")
    return text


def _valid_arguments(text: str) -> str:
    _words(text)
    return text


# An Engine's datagen command template.
DatagenCommand = Annotated[
    str, Field(min_length=1, max_length=_MAX_LENGTH), AfterValidator(_valid_command)
]
# The extra arguments that take the place of `{extra}`; empty for none.
DatagenArguments = Annotated[str, Field(max_length=_MAX_LENGTH), AfterValidator(_valid_arguments)]


def chunk_command(  # noqa: PLR0913  # the template and one value per placeholder
    command: str, extra_args: str, *, exe: PurePath, games: int, out: PurePath, seed: int
) -> list[str]:
    """The words that play one Chunk: a DatagenCommand with its placeholders filled in, and
    its `{extra}` replaced by the words of the DatagenArguments, taken as they are."""
    values = {_EXE: str(exe), "{games}": str(games), "{out}": str(out), "{seed}": str(seed)}
    words: list[str] = []
    for word in _words(command):
        if word == _EXTRA:
            words += _words(extra_args)
        else:
            # In one pass, so that a path with braces in it is never filled in itself.
            words.append(_PLACEHOLDER.sub(lambda found: values[found[0]], word))
    return words
