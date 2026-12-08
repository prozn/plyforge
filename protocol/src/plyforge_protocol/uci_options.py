"""One extra-options field, shared by saved settings and fastchess delivery.

Whitespace separates name=value pairs. Quote names or values containing spaces, as
in '"Move Overhead"=10 Style="Very Solid"'. A higher defaults layer replaces this
whole field; parsing never merges it with another layer.
"""

import shlex
from typing import TYPE_CHECKING, Annotated

from pydantic import AfterValidator

if TYPE_CHECKING:
    from collections.abc import Iterator

MAX_OPTION_NAME = 64
MAX_OPTION_VALUE = 256

_RESERVED_SETTINGS = {
    "threads": "the side's Threads setting",
    "hash": "the side's Hash setting",
    "syzygypath": "the worker's Syzygy table paths",
    "syzygyprobelimit": "the test's Syzygy tables setting",
}
RESERVED_OPTION_NAMES = frozenset(_RESERVED_SETTINGS)


def _pairs(text: str) -> Iterator[tuple[str, str]]:
    """Split at unquoted whitespace and the first unquoted, unescaped equals sign.

    Keep quotes until each name and value is decoded separately, so an equals sign
    inside a quoted name cannot silently become the name/value separator.
    """
    start = 0
    separator: int | None = None
    quote = ""
    escaped = False
    for index, char in enumerate(text + " "):
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = ""
        elif char in ("'", '"'):
            quote = char
        elif char == "=" and separator is None:
            separator = index
        elif char in " \t\r\n":
            if index > start:
                if separator is None:
                    msg = "Use name=value for each extra UCI option"
                    raise ValueError(msg)
                # Joining also decodes an empty value to an empty string.
                yield (
                    "".join(shlex.split(text[start:separator])),
                    "".join(shlex.split(text[separator + 1 : index])),
                )
            start = index + 1
            separator = None
    if start < len(text):
        # Let shlex report its precise unmatched-quote or dangling-escape error.
        shlex.split(text[start:])


def parse_options(text: str) -> dict[str, str]:
    """Read a complete field, or raise ValueError with a message for its editor."""
    if "\n" in text or "\r" in text:
        msg = "UCI options cannot contain line breaks"
        raise ValueError(msg)
    options: dict[str, str] = {}
    seen: set[str] = set()
    for name, value in _pairs(text):
        if not name.strip() or "=" in name or len(name) > MAX_OPTION_NAME:
            msg = (
                f"Use name=value; option names must have 1-{MAX_OPTION_NAME} characters, and no '='"
            )
            raise ValueError(msg)
        if len(value) > MAX_OPTION_VALUE:
            msg = f"{name}: option values must have at most {MAX_OPTION_VALUE} characters"
            raise ValueError(msg)
        # UCI allows arbitrary whitespace between tokens. Compare names as the
        # engine will read them, so spacing cannot bypass reserved or duplicate names.
        key = " ".join(name.split()).lower()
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
