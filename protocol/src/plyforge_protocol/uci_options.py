"""One extra-options field, shared by saved settings and fastchess delivery.

Whitespace separates name=value pairs. Quote names or values containing spaces, as
in '"Move Overhead"=10 Style="Very Solid"'. A higher defaults layer replaces this
whole field; parsing never merges it with another layer.
"""

import shlex
from typing import Annotated

from pydantic import AfterValidator

MAX_OPTION_NAME = 64
MAX_OPTION_VALUE = 256

_RESERVED_SETTINGS = {
    "threads": "the side's Threads setting",
    "hash": "the side's Hash setting",
    "syzygypath": "the worker's Syzygy table paths",
    "syzygyprobelimit": "the test's Syzygy tables setting",
}
RESERVED_OPTION_NAMES = frozenset(_RESERVED_SETTINGS)


def parse_options(text: str) -> dict[str, str]:
    """Read a complete field, or raise ValueError with a message for its editor."""
    if "\n" in text or "\r" in text:
        msg = "UCI options cannot contain line breaks"
        raise ValueError(msg)
    options: dict[str, str] = {}
    seen: set[str] = set()
    for pair in shlex.split(text):
        name, separator, value = pair.partition("=")
        if not separator or not name.strip() or len(name) > MAX_OPTION_NAME:
            msg = "Use name=value; option names must have 1-64 characters and no '='"
            raise ValueError(msg)
        if len(value) > MAX_OPTION_VALUE:
            msg = f"{name}: option values must have at most 256 characters"
            raise ValueError(msg)
        key = name.lower()
        if key in _RESERVED_SETTINGS:
            msg = f"{name} is set by {_RESERVED_SETTINGS[key]}"
            raise ValueError(msg)
        if key in seen:
            msg = f"{name} is given twice; UCI option names ignore case"
            raise ValueError(msg)
        seen.add(key)
        options[name] = value
    return options


def _checked_options(text: str) -> str:
    parse_options(text)
    return text


ExtraOptions = Annotated[str, AfterValidator(_checked_options)]
