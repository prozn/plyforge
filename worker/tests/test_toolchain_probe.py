"""The toolchain probe, run against recorded tool outputs.

`data/toolchain/` holds real outputs: `gcc-15-…` from GCC 15.2 on x86-64 Linux and
`clang-22-…` from the clang 22.1 inside zig 0.15 (`python -m ziglang cc`), and
`rustc-1.99-…` from `rustc --print cfg -C target-cpu=native` on the same machine. Apple's
`g++` shim is a trimmed dump of the macros that matter, written by hand, since no Mac
was at hand to record one.
"""

import platform
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from plyforge_protocol import CpuFlag
from plyforge_worker.toolchain import ToolchainError, probe_toolchain

if TYPE_CHECKING:
    from collections.abc import Sequence

DATA = Path(__file__).parent / "data" / "toolchain"
GCC_DUMP = (DATA / "gcc-15-linux-x86_64-native.txt").read_text()
CLANG_DUMP = (DATA / "clang-22-linux-x86_64-native.txt").read_text()
APPLE_GXX_DUMP = (DATA / "apple-clang-15-gxx-shim-arm64-native.txt").read_text()
RUSTC_CFG = (DATA / "rustc-1.99-linux-x86_64-native-cfg.txt").read_text()
RUST = {
    ("rustc", "--version"): "rustc 1.99.1 (58cf8f9c3 2026-10-13)\n",
    ("cargo", "--version"): "cargo 1.99.1 (5f94df478 2026-08-27)\n",
}
RUST_NATIVE_CFG = ("rustc", "--print", "cfg", "-C", "target-cpu=native")

pytestmark = pytest.mark.anyio

DUMP = ("-dM", "-E", "-x", "c", "-")
NATIVE_DUMP = ("-march=native", *DUMP)

BASICS = {
    ("git", "--version"): "git version 2.53.0\n",
    ("make", "--version"): "GNU Make 4.4.1\nBuilt for x86_64-pc-linux-gnu\n",
}


def c_compiler(cc: str, cxx: str, dump: str) -> dict[tuple[str, ...], str]:
    return {
        (cc, *DUMP): dump,
        (cc, *NATIVE_DUMP): dump,
        (cxx, *DUMP): dump,
        (cxx, *NATIVE_DUMP): dump,
    }


class FakeTools:
    """Answers each command from recorded output; any other command is not found."""

    def __init__(self, outputs: dict[tuple[str, ...], str]) -> None:
        self.outputs = outputs

    async def __call__(self, command: Sequence[str]) -> str | None:
        return self.outputs.get(tuple(command))


async def test_gcc_git_make_and_rust_report_their_versions() -> None:
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", GCC_DUMP),
            ("rustc", "--version"): "rustc 1.99.1 (58cf8f9c3 2026-10-13)\n",
            ("cargo", "--version"): "cargo 1.99.1 (5f94df478 2026-08-27)\n",
        }
    )

    toolchain = await probe_toolchain(tools)

    assert toolchain.versions() == {
        "git": "2.53.0",
        "make": "4.4.1",
        "gcc": "15.2.0",
        "rust": "1.99.1",
    }
    assert toolchain.tools["gcc"].make_vars == {"CC": "gcc", "CXX": "g++"}
    assert toolchain.tools["rust"].make_vars == {}


async def test_cpu_flags_come_from_the_compilers_native_macros() -> None:
    tools = FakeTools({**BASICS, **c_compiler("gcc", "g++", GCC_DUMP)})

    toolchain = await probe_toolchain(tools)

    flags = toolchain.tools["gcc"].cpu_flags
    assert {CpuFlag.SSE2, CpuFlag.SSE42, CpuFlag.POPCNT, CpuFlag.AVX2, CpuFlag.BMI2} <= flags
    assert CpuFlag.AVX512F not in flags
    assert CpuFlag.NEON not in flags


async def test_rusts_cpu_flags_come_from_rustcs_native_target_features() -> None:
    tools = FakeTools({**BASICS, **RUST, RUST_NATIVE_CFG: RUSTC_CFG})

    flags = (await probe_toolchain(tools)).tools["rust"].cpu_flags

    assert {CpuFlag.SSE41, CpuFlag.SSE42, CpuFlag.AVX2, CpuFlag.BMI, CpuFlag.FMA} <= flags
    assert CpuFlag.AVX512F not in flags


async def test_each_compiler_reports_the_cpu_flags_it_sees() -> None:
    """An older compiler may not know a flag the CPU has: its `-march=native` leaves it
    out, so a build with it can't use the flag."""
    no_avx2 = GCC_DUMP.replace("#define __AVX2__ 1\n", "")
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", no_avx2),
            **c_compiler("clang", "clang++", CLANG_DUMP),
            ("llvm-profdata", "--version"): "LLVM version 22.1.8\n",
        }
    )

    toolchain = await probe_toolchain(tools)

    assert CpuFlag.AVX2 not in toolchain.tools["gcc"].cpu_flags
    assert CpuFlag.AVX2 in toolchain.tools["clang"].cpu_flags


async def test_clang_counts_only_with_a_matching_llvm_profdata() -> None:
    clang = c_compiler("clang", "clang++", CLANG_DUMP)
    missing = FakeTools({**BASICS, **clang})
    other_major = FakeTools(
        {**BASICS, **clang, ("llvm-profdata", "--version"): "Ubuntu LLVM version 18.1.3\n"}
    )
    matching = FakeTools(
        {
            **BASICS,
            **clang,
            ("llvm-profdata", "--version"): "Ubuntu LLVM version 18.1.3\n",
            ("llvm-profdata-22", "--version"): "Ubuntu LLVM version 22.1.8\n  Optimized build.\n",
        }
    )

    assert "clang" not in (await probe_toolchain(missing)).tools
    assert "clang" not in (await probe_toolchain(other_major)).tools
    found = (await probe_toolchain(matching)).tools["clang"]
    assert found.version == "22.1.8"
    assert found.make_vars == {"CC": "clang", "CXX": "clang++"}


async def test_apples_gxx_shim_reports_as_clang() -> None:
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", APPLE_GXX_DUMP),
            ("xcrun", "llvm-profdata", "--version"): "Apple LLVM version 15.0.0\n",
        }
    )

    toolchain = await probe_toolchain(tools)

    assert "gcc" not in toolchain.tools
    assert toolchain.tools["clang"].version == "15.0.0"
    assert {CpuFlag.NEON, CpuFlag.DOTPROD} <= toolchain.tools["clang"].cpu_flags


async def test_cc_and_cxx_pin_the_compilers_paths() -> None:
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", CLANG_DUMP),  # not the one wanted
            **c_compiler("/opt/gcc-15/bin/gcc", "/opt/gcc-15/bin/g++", GCC_DUMP),
        }
    )

    toolchain = await probe_toolchain(tools, cc="/opt/gcc-15/bin/gcc", cxx="/opt/gcc-15/bin/g++")

    assert toolchain.tools["gcc"].make_vars == {
        "CC": "/opt/gcc-15/bin/gcc",
        "CXX": "/opt/gcc-15/bin/g++",
    }


async def test_pinned_paths_that_are_no_compiler_pair_are_an_error() -> None:
    tools = FakeTools({**BASICS, **c_compiler("gcc", "g++", GCC_DUMP)})

    with pytest.raises(ToolchainError):
        await probe_toolchain(tools, cc="/opt/nothing/cc", cxx="/opt/nothing/c++")


async def test_a_hidden_compiler_is_not_reported() -> None:
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", GCC_DUMP),
            **RUST,
        }
    )

    toolchain = await probe_toolchain(tools, hidden={"gcc"})

    assert set(toolchain.tools) == {"git", "make", "rust"}


async def test_rust_needs_cargo_beside_rustc() -> None:
    tools = FakeTools({**BASICS, ("rustc", "--version"): "rustc 1.99.1 (58cf8f9c3)\n"})

    assert "rust" not in (await probe_toolchain(tools)).tools


# A flag every CPU of the architecture has, so every compiler's native flags show it.
BASELINE_FLAG = {"x86_64": CpuFlag.SSE2, "AMD64": CpuFlag.SSE2, "arm64": CpuFlag.NEON}
BASELINE_FLAG["aarch64"] = CpuFlag.NEON


@pytest.mark.native
async def test_the_probe_reads_this_machines_real_tools() -> None:
    """Runs the real tools: `just test-worker` includes it. Each tool found must give a
    version, and each compiler found the CPU flags every CPU of this architecture has."""
    toolchain = await probe_toolchain()

    for tool in ("git", "make"):
        if shutil.which(tool):
            assert toolchain.versions()[tool][0].isdigit()
    compilers = [name for name in ("gcc", "clang", "rust") if name in toolchain.tools]
    if shutil.which("rustc") and shutil.which("cargo"):
        assert "rust" in compilers
    baseline = BASELINE_FLAG.get(platform.machine())
    for compiler in compilers:
        found = toolchain.tools[compiler]
        assert found.version[0].isdigit()
        if baseline is not None:
            assert baseline in found.cpu_flags, f"{compiler} sees no {baseline}"
