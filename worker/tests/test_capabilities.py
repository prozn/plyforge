"""What the worker reports beyond its toolchain, and how a Batch's settings reach
fastchess."""

import os
from pathlib import Path

import pytest
from fake_batch import batch
from fake_toolchain import BASICS, FakeTools
from pydantic import ValidationError

from plyforge_protocol import Capabilities, OperatingSystem
from plyforge_worker.capabilities import ProbeOptions, probe_machine, syzygy_pieces
from plyforge_worker.games import fastchess_command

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


def test_single_threaded_games_are_pinned_to_the_cpu_list() -> None:
    command = fastchess_command(
        Path("fc"), batch(), (Path("d"), Path("b")), "1+0", affinity=(0, 2, 4, 5)
    )

    assert command[command.index("-use-affinity") + 1] == "0,2,4-5"


def test_multi_threaded_games_and_workers_without_a_list_are_not() -> None:
    threaded = fastchess_command(
        Path("fc"), batch(base_threads=2), (Path("d"), Path("b")), "1+0", affinity=(0, 2)
    )
    unlisted = fastchess_command(Path("fc"), batch(), (Path("d"), Path("b")), "1+0")

    assert "-use-affinity" not in threaded
    assert "-use-affinity" not in unlisted


@pytest.mark.anyio
async def test_capabilities_report_the_cpu_list_in_use() -> None:
    cpus = [4, 6]

    machine = await probe_machine(
        ProbeOptions(threads=len(cpus), cpus=tuple(cpus)), FakeTools(BASICS)
    )

    assert machine.capabilities.threads == len(cpus)
    assert machine.capabilities.cpu_list == cpus


@pytest.mark.parametrize(
    ("threads", "cpu_list"),
    [(3, [0, 2]), (2, [0, 0])],
    ids=["too few CPUs", "a CPU twice"],
)
def test_a_cpu_list_names_one_distinct_cpu_per_thread(threads: int, cpu_list: list[int]) -> None:
    with pytest.raises(ValidationError, match="one distinct CPU for each thread"):
        Capabilities(os=OperatingSystem.LINUX, arch="x86_64", threads=threads, cpu_list=cpu_list)


def test_more_slots_than_listed_cpus_plays_without_use_affinity() -> None:
    """fastchess refuses a list shorter than its concurrency, so it is left out; the hard
    mask still keeps the games on the worker's CPUs."""
    command = fastchess_command(
        Path("fc"), batch(concurrency=3), (Path("d"), Path("b")), "1+0", affinity=(0, 2)
    )

    assert "-use-affinity" not in command


@pytest.mark.parametrize(
    ("tc", "limit"),
    [
        ("20+0.2", ["tc=20+0.2"]),  # a clock, with no time margin
        ("40/120", ["tc=40/120"]),
        ("MT=154", ["st=0.154", "timemargin=250"]),
        ("MT=2000", ["st=2", "timemargin=250"]),
        ("MT=9223372036854775807", ["st=9223372036854775.807", "timemargin=250"]),  # exact
        ("N=25000", ["tc=inf", "nodes=25000"]),
        ("D=12", ["tc=inf", "depth=12"]),
    ],
)
def test_both_engines_search_to_the_batchs_time_control(tc: str, limit: list[str]) -> None:
    command = fastchess_command(Path("fc"), batch(), (Path("dev"), Path("base")), tc)

    dev = command[command.index("cmd=dev") + 2 : command.index("cmd=base") - 1]
    base = command[command.index("cmd=base") + 2 :]
    assert (dev, base) == (limit, limit)


def test_each_side_gets_its_extra_options_and_blank_passes_none() -> None:
    command = fastchess_command(
        Path("fc"),
        batch(
            dev_options='Contempt=10 "Move Overhead"=25 Style="Very Solid" Empty=', base_options=""
        ),
        (Path("dev"), Path("base")),
        "1+0",
    )
    dev = command[command.index("cmd=dev") : command.index("cmd=base") - 1]
    base = command[command.index("cmd=base") :]
    assert [arg for arg in dev if arg.startswith("option.")] == [
        "option.Contempt=10",
        "option.Move Overhead=25",
        "option.Style=Very Solid",
        "option.Empty=",
    ]
    assert not any(arg.startswith("option.") for arg in base)
