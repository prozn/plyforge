"""What the worker tells the instance about the machine it runs on."""

import platform
import sys
from pathlib import Path


def _linux_cpu(cpuinfo: Path) -> str | None:
    try:
        text = cpuinfo.read_text(errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key.strip() in {"model name", "Hardware", "Processor"} and value.strip():
            return value.strip()
    return None


def cpu_name() -> str | None:
    """The CPU's model name as the operating system gives it, if it can tell."""
    name = _linux_cpu(Path("/proc/cpuinfo")) if sys.platform == "linux" else None
    return (name or platform.processor())[:200] or None
