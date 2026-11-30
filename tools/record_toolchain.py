"""Record this machine's compiler outputs into `toolchain_outputs/`, for the probe tests.

    uv run just record-toolchain               # gcc, clang and rustc from PATH
    uv run just record-toolchain gcc-13 g++    # these C compilers instead

Each C compiler's `-march=native -dM -E` dump is written as
`<compiler>-<major>-<os>-<arch>-native.txt`, named for the compiler its macros say it
is (Apple's `g++` records as clang), and rustc's `--print cfg -C target-cpu=native` as
`rustc-<major>.<minor>-<os>-<arch>-native-cfg.txt`. Add what each file is to the list
in `fake_toolchain.py`.
"""

import platform
import subprocess
import sys
from pathlib import Path

from plyforge_protocol import operating_system
from plyforge_protocol.toolchain import RUST_TARGET_FEATURES, c_compiler

OUTPUTS = Path(__file__).with_name("toolchain_outputs")
NATIVE_DUMP = ("-march=native", "-dM", "-E", "-x", "c", "-")


def _run(command: list[str]) -> str | None:
    try:
        result = subprocess.run(  # noqa: S603  # compilers named by the person recording
            command, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def _machine() -> str:
    os_name = operating_system(sys.platform)
    return f"{os_name.value if os_name else sys.platform}-{platform.machine().lower()}"


def record(compilers: list[str], *, rust: bool) -> list[Path]:
    """Record each C compiler's dump, and rustc's target features if `rust`."""
    written: list[Path] = []
    for compiler in compilers:
        dump = _run([compiler, *NATIVE_DUMP])
        identified = None if dump is None else c_compiler(dump)
        if dump is None or identified is None:
            print(f"skipped {compiler}: no -march=native -dM -E dump")
            continue
        major = identified.version.split(".")[0]
        path = OUTPUTS / f"{identified.tool}-{major}-{_machine()}-native.txt"
        path.write_text(dump)
        written.append(path)
    if not rust:
        return written
    cfg = _run(["rustc", "--print", "cfg", "-C", "target-cpu=native"])
    version = _run(["rustc", "--version"])
    if cfg is not None and version is not None and any(f in cfg for f in RUST_TARGET_FEATURES):
        major_minor = ".".join(version.split()[1].split(".")[:2])
        path = OUTPUTS / f"rustc-{major_minor}-{_machine()}-native-cfg.txt"
        path.write_text(cfg)
        written.append(path)
    return written


if __name__ == "__main__":
    named = sys.argv[1:]
    for path in record(named or ["gcc", "clang"], rust=not named):
        print(f"wrote {path}")
