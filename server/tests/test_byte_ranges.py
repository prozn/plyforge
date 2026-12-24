"""What part of a file a `Range` header asks for, by the rules of RFC 9110, section 14."""

from http import HTTPStatus

import pytest

from plyforge import byte_ranges
from plyforge.problems import Problem


@pytest.mark.parametrize(
    ("header", "part"),
    [
        ("bytes=0-9", range(10)),
        ("bytes=10-10", range(10, 11)),
        ("bytes=10-", range(10, 100)),
        ("bytes=10-200", range(10, 100)),
        ("bytes=-5", range(95, 100)),
        ("bytes=-200", range(100)),
        ("Bytes=0-9", range(10)),
    ],
)
def test_one_range_gives_that_part(header: str, part: range) -> None:
    assert byte_ranges.requested(header, 100) == part


@pytest.mark.parametrize(
    "header", [None, "", "bytes=0-1,5-6", "bytes=9-3", "bytes=-", "bytes=x-", "games=0-1"]
)
def test_several_ranges_or_an_invalid_one_are_ignored(header: str | None) -> None:
    assert byte_ranges.requested(header, 100) is None


@pytest.mark.parametrize("header", ["bytes=100-", "bytes=150-160", "bytes=-0"])
def test_a_range_past_the_end_is_refused_with_the_length(header: str) -> None:
    with pytest.raises(Problem) as refused:
        byte_ranges.requested(header, 100)

    assert refused.value.body.status == HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE
    assert refused.value.headers == {"Content-Range": "bytes */100"}
