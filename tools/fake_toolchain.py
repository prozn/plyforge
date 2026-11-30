"""A fake command runner for the worker's toolchain probe, answering from recorded output.

The outputs in `toolchain_outputs/` are real, recorded with `just record-toolchain`
unless noted, and each name says where it came from:

- `gcc-15-linux-x86_64-native.txt`: `echo | gcc -march=native -dM -E -x c -`, GCC 15.2
  on x86-64 Linux, a CPU with AVX2 and no AVX-512.
- `clang-22-linux-x86_64-native.txt`: the same from the clang 22.1 inside zig 0.15
  (`python -m ziglang cc`), on the same machine.
- `rustc-1.99-linux-x86_64-native-cfg.txt`: `rustc --print cfg -C target-cpu=native`,
  on the same machine.
- `apple-clang-15-gxx-shim-arm64-native.txt`: written by hand, not recorded: a trimmed
  dump of the macros that matter from Apple's `g++` shim, since no Mac was at hand.
  Replace it with a recording.

`FakeTools` answers the exact commands the probe runs; any other command is "not
found". The helpers build the answers for a compiler pair, git, make and rust.
"""

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

OUTPUTS = Path(__file__).with_name("toolchain_outputs")
GCC_DUMP = (OUTPUTS / "gcc-15-linux-x86_64-native.txt").read_text()
CLANG_DUMP = (OUTPUTS / "clang-22-linux-x86_64-native.txt").read_text()
APPLE_GXX_DUMP = (OUTPUTS / "apple-clang-15-gxx-shim-arm64-native.txt").read_text()
RUSTC_CFG = (OUTPUTS / "rustc-1.99-linux-x86_64-native-cfg.txt").read_text()

DUMP = ("-dM", "-E", "-x", "c", "-")
NATIVE_DUMP = ("-march=native", *DUMP)
RUST_NATIVE_CFG = ("rustc", "--print", "cfg", "-C", "target-cpu=native")

Outputs = dict[tuple[str, ...], str]

BASICS: Outputs = {
    ("git", "--version"): "git version 2.53.0\n",
    ("make", "--version"): "GNU Make 4.4.1\nBuilt for x86_64-pc-linux-gnu\n",
}
RUST: Outputs = {
    ("rustc", "--version"): "rustc 1.99.1 (58cf8f9c3 2026-10-13)\n",
    ("cargo", "--version"): "cargo 1.99.1 (5f94df478 2026-08-27)\n",
}


def c_compiler(cc: str, cxx: str, dump: str, cxx_dump: str | None = None) -> Outputs:
    """A C and C++ compiler pair answering with `dump`; the C++ one with `cxx_dump`, if
    given."""
    return {
        (cc, *DUMP): dump,
        (cc, *NATIVE_DUMP): dump,
        (cxx, *DUMP): cxx_dump or dump,
        (cxx, *NATIVE_DUMP): cxx_dump or dump,
    }


def llvm_profdata(version: str) -> Outputs:
    return {("llvm-profdata", "--version"): f"Ubuntu LLVM version {version}\n"}


def without_macro(dump: str, macro: str) -> str:
    """A dump as a compiler that doesn't define `macro` would give it."""
    return "".join(line for line in dump.splitlines(keepends=True) if f" {macro} " not in line)


class FakeTools:
    """Answers each command from recorded output; any other command is not found.
    `outputs` may be changed between probes, as installing a tool would."""

    def __init__(self, outputs: Outputs) -> None:
        self.outputs = outputs

    async def __call__(self, command: Sequence[str]) -> str | None:
        return self.outputs.get(tuple(command))
