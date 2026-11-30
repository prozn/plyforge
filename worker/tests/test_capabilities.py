"""What the worker reports beyond its toolchain, and how a Batch's settings reach
fastchess."""

import os
from pathlib import Path

from plyforge_protocol import Batch
from plyforge_worker.capabilities import syzygy_pieces
from plyforge_worker.games import fastchess_command

SHA = "0" * 40


def batch(**settings: object) -> Batch:
    side = {
        "engine": "stub",
        "repo_url": "file:///stub.git",
        "ref": "main",
        "sha": SHA,
        "build_dir": "src",
        "compilers": [{"compiler": "gcc"}],
    }
    return Batch.model_validate(
        {
            "id": 1,
            "test_id": 1,
            "pair_start": 0,
            "pair_count": 4,
            "opening_seed": 7,
            "concurrency": 2,
            "dev_threads": 1,
            "base_threads": 1,
            "tc": "10+0.1",
            "dev": side,
            "base": side,
            "lease_seconds": 300,
            **settings,
        }
    )


# The first bytes of every Syzygy WDL table, and of a DTZ table.
WDL_MAGIC = bytes([0x71, 0xE8, 0x23, 0x5D])
DTZ_MAGIC = bytes([0xD7, 0x66, 0x0C, 0xA5])
THREE_PIECES = 3
FIVE_PIECES = 5


def table(directory: Path, name: str, content: bytes = WDL_MAGIC + bytes(60)) -> None:
    directory.mkdir(exist_ok=True)
    (directory / name).write_bytes(content)


def test_syzygy_pieces_come_from_the_largest_wdl_table(tmp_path: Path) -> None:
    three, six = tmp_path / "345", tmp_path / "6"
    table(three, "KQvK.rtbw")
    table(three, "KRPvKP.rtbw")
    table(three, "KRPvKP.rtbz", DTZ_MAGIC + bytes(60))
    table(three, "README.txt", b"tables")
    table(six, "KQRvKQR.rtbz", DTZ_MAGIC + bytes(60))  # DTZ only: no WDL, so no count

    assert syzygy_pieces(os.pathsep.join([str(three), str(six)])) == FIVE_PIECES
    assert syzygy_pieces(str(six)) is None
    assert syzygy_pieces(str(tmp_path / "missing")) is None


def test_a_file_named_like_a_table_is_not_one(tmp_path: Path) -> None:
    table(tmp_path, "KQvK.rtbw")
    table(tmp_path, "KQRvKQR.rtbw", b"")
    (tmp_path / "KQRvKRB.rtbw").mkdir()

    assert syzygy_pieces(str(tmp_path)) == THREE_PIECES  # KQvK, the only real table


def test_engines_get_their_sides_threads_beyond_one() -> None:
    command = fastchess_command(
        Path("fastchess"), batch(dev_threads=4), (Path("dev"), Path("base")), "10+0.1"
    )

    dev = command[command.index("cmd=dev") :]
    base = command[command.index("cmd=base") :]
    assert "option.Threads=4" in dev[: dev.index("-engine")]
    assert not any(arg.startswith("option.Threads") for arg in base)


def test_a_test_needing_syzygy_adjudicates_with_the_workers_tables() -> None:
    plain = fastchess_command(Path("fc"), batch(), (Path("d"), Path("b")), "1+0", "/tb")
    needed = fastchess_command(Path("fc"), batch(syzygy=6), (Path("d"), Path("b")), "1+0", "/tb")

    assert "-tb" not in plain
    assert needed[needed.index("-tb") : needed.index("-tb") + 4] == ["-tb", "/tb", "-tbpieces", "6"]
