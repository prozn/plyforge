"""The source of an SPSA test's random draws, replaced by fake draws in tests."""

import secrets
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from plyforge_protocol import Sign

_SIGNS: tuple[Sign, Sign] = (1, -1)


class Draws(Protocol):
    """Random draws for issuing Perturbations."""

    def sign(self) -> Sign:
        """Which way a Perturbation nudges one parameter for Dev: 1 or -1, evenly."""
        ...

    def fraction(self) -> float:
        """A uniform draw in [0, 1), for rounding an integer parameter's values."""
        ...


class SystemDraws:
    """Draws from the operating system's randomness."""

    def __init__(self) -> None:
        self._random = secrets.SystemRandom()

    def sign(self) -> Sign:
        return self._random.choice(_SIGNS)

    def fraction(self) -> float:
        return self._random.random()
