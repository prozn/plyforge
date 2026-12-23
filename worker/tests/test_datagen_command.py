"""Filling in an Engine's datagen command template for one Chunk."""

from pathlib import PurePosixPath

from plyforge_protocol import chunk_command


def test_placeholders_are_filled_in_and_extra_arguments_kept_as_words() -> None:
    command = chunk_command(
        "{exe} datagen --games={games} --out='{out}' {extra} --seed {seed}",
        "--book 'my book.epd' --literal {seed}",
        exe=PurePosixPath("/builds/{seed}/engine"),
        games=250,
        out=PurePosixPath("/worker home/7.vf"),
        seed=2**64 - 1,
    )

    assert command == [
        "/builds/{seed}/engine",
        "datagen",
        "--games=250",
        "--out=/worker home/7.vf",
        "--book",
        "my book.epd",
        "--literal",
        "{seed}",
        "--seed",
        "18446744073709551615",
    ]
