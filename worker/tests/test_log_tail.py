"""Cutting a failed build's output to the 64 KB the instance keeps."""

import pytest
from pydantic import ValidationError

from plyforge_protocol import LOG_TAIL_BYTES, BuildFailure, log_tail


def test_a_long_log_keeps_its_last_64_kb() -> None:
    output = b"early line\n" + b"x" * LOG_TAIL_BYTES + b"\nerror: the end\n"

    tail = log_tail(output)

    assert tail.endswith("\nerror: the end\n")
    assert "early line" not in tail
    assert len(tail.encode()) == LOG_TAIL_BYTES


def test_a_character_the_cut_splits_is_dropped() -> None:
    output = "é".encode() * LOG_TAIL_BYTES  # two bytes each

    tail = log_tail(output)

    assert tail == "é" * (LOG_TAIL_BYTES // 2)


def test_bytes_that_are_not_utf8_stay_within_64_kb() -> None:
    # Each stray byte becomes a three-byte replacement character.
    tail = log_tail(b"\xff" * LOG_TAIL_BYTES)

    assert set(tail) == {"�"}
    assert len(tail.encode()) <= LOG_TAIL_BYTES


def test_nul_bytes_become_replacement_characters() -> None:
    # Postgres text can't hold a NUL, and a compiler may print one.
    assert log_tail(b"cc: error\x00 here\n") == "cc: error\ufffd here\n"


def test_a_log_with_a_nul_is_refused() -> None:
    with pytest.raises(ValidationError):
        BuildFailure(failed="dev", error="make failed", log="cc: error\x00")


def test_a_log_over_64_kb_is_refused() -> None:
    with pytest.raises(ValidationError):
        BuildFailure(failed="dev", error="make failed", log="é" * LOG_TAIL_BYTES)
