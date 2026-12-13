"""The toolchain probe, run against recorded tool outputs.

`tools/fake_toolchain.py` says where each recorded output came from.
"""

import platform
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from fake_toolchain import (
    APPLE_GXX_DUMP,
    BASICS,
    CLANG_DUMP,
    GCC_DUMP,
    RUST,
    RUST_NATIVE_CFG,
    RUSTC_CFG,
    FakeTools,
    c_compiler,
    llvm_profdata,
    without_macro,
)

from plyforge_protocol import CpuFlag
from plyforge_worker.toolchain import ToolchainError, probe_toolchain, run_tool

pytestmark = pytest.mark.anyio


async def test_gcc_git_make_and_rust_report_their_versions() -> None:
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", GCC_DUMP),
            **RUST,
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
    no_avx2 = without_macro(GCC_DUMP, "__AVX2__")
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", no_avx2),
            **c_compiler("clang", "clang++", CLANG_DUMP),
            **llvm_profdata("22.1.8"),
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


# A compiler directory outside PATH, absolute on this platform as the probe makes pinned
# paths: under `C:\\opt` on Windows.
GCC_15_DIR = Path("/opt/gcc-15/bin").absolute()


async def test_cc_and_cxx_pin_the_compilers_paths() -> None:
    cc, cxx = str(GCC_15_DIR / "gcc"), str(GCC_15_DIR / "g++")
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", CLANG_DUMP),  # not the one wanted
            **c_compiler(cc, cxx, GCC_DUMP),
        }
    )

    toolchain = await probe_toolchain(tools, cc=cc, cxx=cxx)

    assert toolchain.tools["gcc"].make_vars == {"CC": cc, "CXX": cxx}


# Absolute as the probe makes it, so only the missing pair is wrong.
NO_COMPILER_DIR = Path("/opt/nothing").absolute()


async def test_pinned_paths_that_are_no_compiler_pair_are_an_error() -> None:
    tools = FakeTools({**BASICS, **c_compiler("gcc", "g++", GCC_DUMP)})

    with pytest.raises(ToolchainError):
        await probe_toolchain(
            tools, cc=str(NO_COMPILER_DIR / "cc"), cxx=str(NO_COMPILER_DIR / "c++")
        )


# Where `toolchain/bin/…`, relative to the working directory, points.
PINNED_DIR = Path("toolchain/bin").absolute()


async def test_relative_pinned_paths_become_absolute() -> None:
    """make runs in the engine's build directory, where a relative path means nothing."""
    cc, cxx = str(PINNED_DIR / "gcc"), str(PINNED_DIR / "g++")
    tools = FakeTools({**BASICS, **c_compiler(cc, cxx, GCC_DUMP)})

    toolchain = await probe_toolchain(tools, cc="toolchain/bin/gcc", cxx="toolchain/bin/g++")

    assert toolchain.tools["gcc"].make_vars == {"CC": cc, "CXX": cxx}


async def test_a_pair_whose_cxx_is_another_version_is_left_out() -> None:
    older = GCC_DUMP.replace("#define __GNUC__ 15", "#define __GNUC__ 9")
    tools = FakeTools({**BASICS, **c_compiler("gcc", "g++", GCC_DUMP, cxx_dump=older)})

    assert "gcc" not in (await probe_toolchain(tools)).tools
    with pytest.raises(ToolchainError):
        await probe_toolchain(tools, cc="gcc", cxx="g++")


async def test_a_pairs_cpu_flags_are_those_both_compilers_see() -> None:
    no_avx2 = without_macro(GCC_DUMP, "__AVX2__")
    tools = FakeTools({**BASICS, **c_compiler("gcc", "g++", GCC_DUMP, cxx_dump=no_avx2)})

    flags = (await probe_toolchain(tools)).tools["gcc"].cpu_flags

    assert CpuFlag.AVX2 not in flags
    assert CpuFlag.BMI2 in flags


def test_a_compiler_reading_stdin_is_not_left_waiting_on_the_workers() -> None:
    """`gcc -dM -E -` reads its source from stdin. A worker started in a terminal keeps
    stdin open, and a compiler waiting on it would time out and drop out of the probe."""
    script = textwrap.dedent(
        """
        import sys, anyio
        from plyforge_worker.toolchain import run_tool
        reader = [sys.executable, "-c", "import sys; print(len(sys.stdin.read()))"]
        print(anyio.run(run_tool, reader))
        """
    )
    worker = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,  # held open, as a terminal would be
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        worker.wait(timeout=20)  # not communicate(), which would close stdin
        assert worker.stdout is not None
        output = worker.stdout.read()
    finally:
        worker.kill()
        for pipe in (worker.stdin, worker.stdout):
            if pipe is not None:
                pipe.close()

    assert output.strip() == "0"


async def test_windows_line_endings_reach_the_parsers_as_newlines() -> None:
    """gcc on Windows ends its `-dM -E` lines with CRLF, and a `\r` left on `__GNUC__`'s
    value would make it no version at all. The recorded outputs are LF, as the recorder
    reads them with `text=True`."""
    crlf = r"import sys; sys.stdout.buffer.write(b'#define __GNUC__ 15\r\n#define X 2\r\n')"

    output = await run_tool([sys.executable, "-c", crlf])

    assert output == "#define __GNUC__ 15\n#define X 2\n"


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
