"""What the worker reports beyond its toolchain, and how a Batch's settings reach
fastchess."""

import os
from pathlib import Path

import pytest
from fake_batch import batch
from fake_toolchain import BASICS, FakeTools
from pydantic import ValidationError

from plyforge_protocol import Capabilities, DrawAdjudication, OperatingSystem, ResignAdjudication
from plyforge_worker.capabilities import ProbeOptions, probe_machine, syzygy_dirs, syzygy_pieces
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

    assert syzygy_pieces([three, six]) == FIVE_PIECES
    assert syzygy_pieces([six]) is None
    assert syzygy_pieces([tmp_path / "missing"]) is None


def test_syzygy_directories_are_separated_as_in_path() -> None:
    text = os.pathsep.join(["/tables/345", "", "/tables/6"])

    assert syzygy_dirs(text) == (Path("/tables/345"), Path("/tables/6"))


def test_a_file_named_like_a_table_is_not_one(tmp_path: Path) -> None:
    table(tmp_path, "KQvK.rtbw")
    table(tmp_path, "KQRvKQR.rtbw", b"")
    (tmp_path / "KQRvKRB.rtbw").mkdir()

    assert syzygy_pieces([tmp_path]) == THREE_PIECES  # KQvK, the only real table


def test_engines_get_their_sides_threads_beyond_one() -> None:
    command = fastchess_command(
        Path("fastchess"), batch(dev_threads=4), (Path("dev"), Path("base")), "10+0.1"
    )

    dev = command[command.index("cmd=dev") :]
    base = command[command.index("cmd=base") :]
    assert "option.Threads=4" in dev[: dev.index("-engine")]
    assert not any(arg.startswith("option.Threads") for arg in base)


def test_a_test_needing_syzygy_adjudicates_with_the_workers_tables() -> None:
    tables = (Path("/tb/345"), Path("/tb/6"))
    plain = fastchess_command(Path("fc"), batch(), (Path("d"), Path("b")), "1+0", tables)
    needed = fastchess_command(Path("fc"), batch(syzygy=6), (Path("d"), Path("b")), "1+0", tables)

    assert "-tb" not in plain
    joined = os.pathsep.join(str(directory) for directory in tables)  # as fastchess reads them
    assert needed[needed.index("-tb") : needed.index("-tb") + 4] == [
        "-tb",
        joined,
        "-tbpieces",
        "6",
    ]


def _flag_args(command: list[str], flag: str, count: int) -> list[str]:
    start = command.index(flag)
    return command[start : start + count]


def test_resign_and_draw_adjudication_flags_are_passed_only_when_enabled() -> None:
    resign = ResignAdjudication(move_count=3, score=600, two_sided=False)
    resign_two_sided = ResignAdjudication(move_count=4, score=500, two_sided=True)
    draw = DrawAdjudication(move_number=34, move_count=8, score=20)
    draw_zero = DrawAdjudication(move_number=40, move_count=6, score=0)

    neither = fastchess_command(Path("fc"), batch(), (Path("d"), Path("b")), "1+0")
    assert "-resign" not in neither
    assert "-draw" not in neither

    only_resign = fastchess_command(Path("fc"), batch(resign=resign), (Path("d"), Path("b")), "1+0")
    assert _flag_args(only_resign, "-resign", 4) == [
        "-resign",
        "movecount=3",
        "score=600",
        "twosided=false",
    ]
    assert "-draw" not in only_resign

    only_draw = fastchess_command(Path("fc"), batch(draw=draw_zero), (Path("d"), Path("b")), "1+0")
    assert _flag_args(only_draw, "-draw", 4) == [
        "-draw",
        "movenumber=40",
        "movecount=6",
        "score=0",
    ]
    assert "-resign" not in only_draw

    both_with_syzygy = fastchess_command(
        Path("fc"),
        batch(resign=resign_two_sided, draw=draw, syzygy=5),
        (Path("d"), Path("b")),
        "1+0",
        (Path("/tb"),),
    )
    assert _flag_args(both_with_syzygy, "-resign", 4) == [
        "-resign",
        "movecount=4",
        "score=500",
        "twosided=true",
    ]
    assert _flag_args(both_with_syzygy, "-draw", 4) == [
        "-draw",
        "movenumber=34",
        "movecount=8",
        "score=20",
    ]
    assert _flag_args(both_with_syzygy, "-tb", 4) == ["-tb", str(Path("/tb")), "-tbpieces", "5"]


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


@pytest.mark.anyio
async def test_relative_syzygy_directories_reach_fastchess_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fastchess runs in a directory of its own, so it couldn't find them relative to
    wherever the worker was started."""
    table(tmp_path / "345", "KQvK.rtbw")
    table(tmp_path / "6", "KQRvKQR.rtbw")
    monkeypatch.chdir(tmp_path)

    machine = await probe_machine(
        ProbeOptions(threads=1, syzygy=(Path("345"), Path("6"))), FakeTools(BASICS)
    )

    assert machine.syzygy == (tmp_path / "345", tmp_path / "6")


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
