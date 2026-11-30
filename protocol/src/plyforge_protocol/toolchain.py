"""The toolchain probe table, the CPU flag names and the compiler versions they share.

Workers run the probe table to find what they can build with, and report it in their
Capabilities. Build profiles name compilers, minimum versions and CPU flags in the
same terms, so the instance can tell which workers can build a test.

Adding a toolchain, such as Go or Zig, is one more `ToolProbe` in `PROBES`.
"""

import enum
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping


class Compiler(enum.StrEnum):
    """A toolchain a Build profile may accept. gcc and clang are passed to `make` as
    `CC=` and `CXX=`; rust builds through the engine's makefile calling cargo."""

    GCC = "gcc"
    CLANG = "clang"
    RUST = "rust"


class OperatingSystem(enum.StrEnum):
    LINUX = "linux"
    MACOS = "macos"
    WINDOWS = "windows"


def operating_system(platform: str) -> OperatingSystem | None:
    """The operating system `sys.platform` names, if it is one workers support."""
    if platform.startswith("linux"):
        return OperatingSystem.LINUX
    if platform == "darwin":
        return OperatingSystem.MACOS
    if platform in {"win32", "cygwin", "msys"}:
        return OperatingSystem.WINDOWS
    return None


class CpuFlag(enum.StrEnum):
    """The fixed list of CPU features a worker reports and a Build profile may require."""

    SSE2 = "sse2"
    SSSE3 = "ssse3"
    SSE41 = "sse41"
    SSE42 = "sse42"
    POPCNT = "popcnt"
    AVX = "avx"
    AVX2 = "avx2"
    BMI = "bmi"
    BMI2 = "bmi2"
    FMA = "fma"
    AVX512F = "avx512f"
    AVX512BW = "avx512bw"
    AVX512DQ = "avx512dq"
    AVX512VL = "avx512vl"
    AVX512VNNI = "avx512vnni"
    AVXVNNI = "avxvnni"
    NEON = "neon"
    DOTPROD = "dotprod"
    SVE = "sve"


# The macro `<compiler> -march=native -dM -E` defines for each CPU flag.
CPU_FLAG_MACROS: Mapping[str, CpuFlag] = {
    "__SSE2__": CpuFlag.SSE2,
    "__SSSE3__": CpuFlag.SSSE3,
    "__SSE4_1__": CpuFlag.SSE41,
    "__SSE4_2__": CpuFlag.SSE42,
    "__POPCNT__": CpuFlag.POPCNT,
    "__AVX__": CpuFlag.AVX,
    "__AVX2__": CpuFlag.AVX2,
    "__BMI__": CpuFlag.BMI,
    "__BMI2__": CpuFlag.BMI2,
    "__FMA__": CpuFlag.FMA,
    "__AVX512F__": CpuFlag.AVX512F,
    "__AVX512BW__": CpuFlag.AVX512BW,
    "__AVX512DQ__": CpuFlag.AVX512DQ,
    "__AVX512VL__": CpuFlag.AVX512VL,
    "__AVX512VNNI__": CpuFlag.AVX512VNNI,
    "__AVXVNNI__": CpuFlag.AVXVNNI,
    "__ARM_NEON": CpuFlag.NEON,
    "__ARM_FEATURE_DOTPROD": CpuFlag.DOTPROD,
    "__ARM_FEATURE_SVE": CpuFlag.SVE,
}

# The target feature `rustc --print cfg -C target-cpu=native` names for each CPU flag.
RUST_TARGET_FEATURES: Mapping[str, CpuFlag] = {
    "sse2": CpuFlag.SSE2,
    "ssse3": CpuFlag.SSSE3,
    "sse4.1": CpuFlag.SSE41,
    "sse4.2": CpuFlag.SSE42,
    "popcnt": CpuFlag.POPCNT,
    "avx": CpuFlag.AVX,
    "avx2": CpuFlag.AVX2,
    "bmi1": CpuFlag.BMI,
    "bmi2": CpuFlag.BMI2,
    "fma": CpuFlag.FMA,
    "avx512f": CpuFlag.AVX512F,
    "avx512bw": CpuFlag.AVX512BW,
    "avx512dq": CpuFlag.AVX512DQ,
    "avx512vl": CpuFlag.AVX512VL,
    "avx512vnni": CpuFlag.AVX512VNNI,
    "avxvnni": CpuFlag.AVXVNNI,
    "neon": CpuFlag.NEON,
    "dotprod": CpuFlag.DOTPROD,
    "sve": CpuFlag.SVE,
}


def in_list_order(flags: Iterable[CpuFlag]) -> list[CpuFlag]:
    """CPU flags in the order of the fixed list, once each."""
    order = list(CpuFlag)
    return sorted(set(flags), key=order.index)


class Identified(NamedTuple):
    """The tool a probe found, as the tool's own output names it, and its version."""

    tool: str
    version: str


_DEFINE = re.compile(r"^#define (\w+)(?: (.*))?$", re.MULTILINE)


def macros(dump: str) -> dict[str, str]:
    """The macros of a `-dM -E` dump, by name."""
    return {name: value or "" for name, value in _DEFINE.findall(dump)}


def cpu_flags(dump: str) -> frozenset[CpuFlag]:
    """The CPU flags a `-march=native -dM -E` dump shows."""
    defined = macros(dump)
    return frozenset(flag for macro, flag in CPU_FLAG_MACROS.items() if macro in defined)


_TARGET_FEATURE = re.compile(r'^target_feature="([^"]+)"$', re.MULTILINE)


def rust_cpu_flags(cfg: str) -> frozenset[CpuFlag]:
    """The CPU flags `rustc --print cfg -C target-cpu=native` shows."""
    return frozenset(
        RUST_TARGET_FEATURES[feature]
        for feature in _TARGET_FEATURE.findall(cfg)
        if feature in RUST_TARGET_FEATURES
    )


def c_compiler(dump: str) -> Identified | None:
    """Which C compiler gave a `-dM -E` dump, and its version.

    clang defines `__GNUC__` too, so `__clang__` decides: Apple's `g++` shim is clang."""
    defined = macros(dump)
    if "__clang__" in defined:
        parts = ("__clang_major__", "__clang_minor__", "__clang_patchlevel__")
        name = Compiler.CLANG
    elif "__GNUC__" in defined:
        parts = ("__GNUC__", "__GNUC_MINOR__", "__GNUC_PATCHLEVEL__")
        name = Compiler.GCC
    else:
        return None
    numbers = [defined.get(part, "0") for part in parts]
    if not all(number.isdigit() for number in numbers):
        return None
    return Identified(name, ".".join(numbers))


def version_after(pattern: str, name: str) -> Callable[[str], Identified | None]:
    """A parser reporting `name` at the version the regex's first group matches."""
    regex = re.compile(pattern, re.MULTILINE)

    def parse(output: str) -> Identified | None:
        match = regex.search(output)
        return None if match is None else Identified(name, match.group(1))

    return parse


_VERSION = r"(\d+(?:\.\d+)+)"


@dataclass(frozen=True)
class Companion:
    """Another executable a tool is only usable with, such as clang's `llvm-profdata`,
    which PGO builds need."""

    name: str
    # Commands tried in turn, until one gives a version. `{major}` is the tool's major
    # version.
    commands: tuple[tuple[str, ...], ...]
    parse: Callable[[str], Identified | None]
    # Whether the companion's major version must be the tool's.
    same_major: bool = False


@dataclass(frozen=True)
class ToolProbe:
    """How to find one tool and read its version.

    Every executable must be found and parse as the same tool. `parse` names the tool
    it found, which may differ from `tool`: Apple's `g++` is clang. The first probe to
    find a tool wins.
    """

    tool: str
    # The executables by role. For C compilers the roles are the make variables they
    # are passed as.
    executables: Mapping[str, str]
    version_args: tuple[str, ...]
    parse: Callable[[str], Identified | None]
    # Pass the executables to make by role, as `CC=` and `CXX=`.
    make_vars: bool = False
    # Arguments for the first executable that show what `native` builds may use, and
    # how to read CPU flags from its output.
    cpu_flag_args: tuple[str, ...] | None = None
    cpu_flag_parse: Callable[[str], frozenset[CpuFlag]] | None = None


_C_VERSION_ARGS = ("-dM", "-E", "-x", "c", "-")
_C_NATIVE_ARGS = ("-march=native", *_C_VERSION_ARGS)


def c_compiler_probe(tool: str, cc: str, cxx: str) -> ToolProbe:
    """A probe of a C and C++ compiler pair, identified by its macros."""
    return ToolProbe(
        tool=tool,
        executables={"CC": cc, "CXX": cxx},
        version_args=_C_VERSION_ARGS,
        parse=c_compiler,
        make_vars=True,
        cpu_flag_args=_C_NATIVE_ARGS,
        cpu_flag_parse=cpu_flags,
    )


PROBES: tuple[ToolProbe, ...] = (
    ToolProbe(
        tool="git",
        executables={"git": "git"},
        version_args=("--version",),
        parse=version_after(rf"git version {_VERSION}", "git"),
    ),
    ToolProbe(
        tool="make",
        executables={"make": "make"},
        version_args=("--version",),
        parse=version_after(rf"GNU Make {_VERSION}", "make"),
    ),
    # clang before gcc, so on macOS the real clang wins over Apple's `g++` shim.
    c_compiler_probe(Compiler.CLANG, "clang", "clang++"),
    c_compiler_probe(Compiler.GCC, "gcc", "g++"),
    ToolProbe(
        tool=Compiler.RUST,
        executables={"rustc": "rustc", "cargo": "cargo"},
        version_args=("--version",),
        parse=version_after(rf"^(?:rustc|cargo) {_VERSION}", Compiler.RUST),
        cpu_flag_args=("--print", "cfg", "-C", "target-cpu=native"),
        cpu_flag_parse=rust_cpu_flags,
    ),
)

# What a tool needs beside it, by the tool `parse` reported.
COMPANIONS: Mapping[str, tuple[Companion, ...]] = {
    Compiler.CLANG: (
        Companion(
            name="llvm-profdata",
            commands=(
                ("llvm-profdata-{major}", "--version"),
                ("llvm-profdata", "--version"),
                ("xcrun", "llvm-profdata", "--version"),
            ),
            parse=version_after(rf"LLVM version {_VERSION}", "llvm-profdata"),
            same_major=True,
        ),
    ),
}


def version_key(version: str) -> tuple[int, ...]:
    """A version as numbers that compare in order, such as `15.0.7` as (15, 0, 7)."""
    return tuple(int(part) for part in re.findall(r"\d+", version))


def major(version: str) -> str:
    return version.split(".", 1)[0]


def at_least(version: str, minimum: str) -> bool:
    """Whether `version` is `minimum` or newer; `15` accepts `15.0.7`."""
    have, need = version_key(version), version_key(minimum)
    width = max(len(have), len(need))
    return have + (0,) * (width - len(have)) >= need + (0,) * (width - len(need))
