"""One extra-options field, shared by saved settings and fastchess delivery.

Whitespace separates name=value pairs. Quote names or values containing spaces, as
in '"Move Overhead"=10 Style="Very Solid"'. A higher defaults layer replaces this
whole field; parsing never merges it with another layer.
"""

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


def option_key(name: str) -> str:
    """The name an engine reads from `setoption name <name> value ...`, for comparing.

    UCI ignores case and the whitespace between tokens, and a name ends at the first
    `value` token, so "Threads value 64" would set Threads.
    """
    tokens = name.lower().split()
    if "value" in tokens:
        tokens = tokens[: tokens.index("value")]
    return " ".join(tokens)


def _pairs(text: str) -> Iterator[tuple[str, str]]:
    """Decode whitespace-separated name=value pairs, quoted and escaped as in a POSIX shell.

    The first equals sign outside quotes and escapes separates a name from its value, so
    one inside a quoted or escaped name stays in the name, to be refused there.
    """
    decoded: list[str] = []
    name: str | None = None
    start = index = 0  # start: where the current pair's raw text begins
    while index <= len(text):
        char = text[index] if index < len(text) else " "
        index += 1
        if char in " \t":
            if index - 1 > start:
                if name is None:
                    msg = f"Use name=value for each extra UCI option, not {text[start : index - 1]}"
                    raise ValueError(msg)
                yield name, "".join(decoded)
            decoded, name, start = [], None, index
        elif char == "\\":
            if index == len(text):
                msg = (
                    f"Escape a character after the backslash in {text[start:]}, "
                    "or write \\\\ for a backslash"
                )
                raise ValueError(msg)
            decoded.append(text[index])
            index += 1
        elif char in "'\"":
            index = _read_quoted(text, index, char, decoded)
            if index < 0:
                msg = f"Close the {char} quote in {text[start:]}"
                raise ValueError(msg)
        elif char == "=" and name is None:
            name, decoded = "".join(decoded), []
        else:
            decoded.append(char)


def _read_quoted(text: str, index: int, quote: str, decoded: list[str]) -> int:
    """Append the quoted text from `index` and return the index after its closing quote, or -1."""
    while index < len(text):
        char = text[index]
        index += 1
        if char == quote:
            return index
        if char == "\\" and quote == '"' and index < len(text) and text[index] in '"\\':
            # Inside double quotes a backslash escapes only a double quote or a backslash.
            char = text[index]
            index += 1
        decoded.append(char)
    return -1


def parse_options(text: str) -> dict[str, str]:
    """Read a complete field, or raise ValueError with a message for its editor."""
    if "\n" in text or "\r" in text:
        msg = "UCI options cannot contain line breaks"
        raise ValueError(msg)
    options: dict[str, str] = {}
    seen: dict[str, str] = {}
    for name, value in _pairs(text):
        if not name.strip() or "=" in name or len(name) > MAX_OPTION_NAME:
            msg = (
                f"Use name=value; option names must have 1-{MAX_OPTION_NAME} characters, and no '='"
            )
            raise ValueError(msg)
        if len(value) > MAX_OPTION_VALUE:
            msg = f"{name}: option values must have at most {MAX_OPTION_VALUE} characters"
            raise ValueError(msg)
        key = option_key(name)
        if key in _RESERVED_SETTINGS:
            tokens = name.split()
            shown = " ".join(tokens[: len(key.split())])
            label = name if shown == " ".join(tokens) else f"{name} (engines read {shown})"
            msg = f"{label} is set by {_RESERVED_SETTINGS[key]}"
            raise ValueError(msg)
        if key in seen:
            msg = (
                f"{name} is given twice, also as {seen[key]}; UCI option names ignore case "
                "and spacing, and end before a 'value' word"
            )
            raise ValueError(msg)
        seen[key] = name
        options[name] = value
    return options


def _checked_options(text: str) -> str:
    parse_options(text)
    return text


ExtraOptions = Annotated[str, AfterValidator(_checked_options)]
