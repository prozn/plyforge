"""HTTP Range requests: the part of a file a download is asked for (RFC 9110, section 14)."""

import re
from http import HTTPStatus

from plyforge.problems import Problem

# Positions of up to 19 digits, which is more than any file's.
_ONE_RANGE = re.compile(r"bytes=([0-9]{0,19})-([0-9]{0,19})", re.IGNORECASE)


def requested(header: str | None, length: int) -> range | None:
    """The bytes of a file of `length` that a `Range` header asks for, or None for all of
    it: with no header, and for one that asks for several ranges or isn't valid, which a
    server may ignore. Raises a Problem for a range with nothing of the file in it, as when
    a client asks for what was added since its copy and nothing was."""
    match = _ONE_RANGE.fullmatch(header.strip()) if header is not None else None
    if match is None:
        return None
    first, last = match.groups()
    if not first and not last:
        return None
    if not first:  # the last so many bytes
        part = range(max(0, length - int(last)), length)
    elif last and int(last) < int(first):
        return None
    else:
        part = range(int(first), min(int(last) + 1, length) if last else length)
    if not part:
        raise Problem(
            HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE,
            "range-not-satisfiable",
            f"The file has {length} bytes, none of them in that range.",
            headers={"Content-Range": f"bytes */{length}"},
        )
    return part
