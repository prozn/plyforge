"""The schedule and update maths of an SPSA test.

Classic asynchronous SPSA as Fishtest and OpenBench run it; `docs/research/spsa.md`
gives the formulas and their sources. One Iteration is one game pair, so the A
constant and the run length are both counted in pairs.

Every function is pure. Creation derives the constants once (`Schedule.derive`).
Assigning a Perturbation and applying its result both go through the same schedule,
at the index k the Perturbation was issued with.
"""

import enum
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence

# Which way a Perturbation nudges a parameter for the plus engine, Dev.
type Sign = Literal[1, -1]

# The least magnitude of an integer parameter, as in OpenBench: below it, stochastic
# rounding would leave Dev and Base on the same value most of the time.
_INT_FLOOR = 0.5


class ParameterKind(enum.StrEnum):
    INT = "int"
    FLOAT = "float"


@dataclass(frozen=True, kw_only=True)
class Settings:
    """The test-wide SPSA settings."""

    iterations: int
    alpha: float = 0.602
    gamma: float = 0.101
    a_ratio: float = 0.1


@dataclass(frozen=True)
class Parameter:
    """One tuned engine option, as the member gives it."""

    name: str
    kind: ParameterKind
    start: float
    minimum: float
    maximum: float
    c_end: float
    r_end: float


@dataclass(frozen=True)
class Constants:
    """The constants derived for one parameter: c_k = c / k^gamma, a_k = a / (A + k)^alpha.

    a comes from the unfloored c_end, as in OpenBench, so an integer parameter whose
    c_end is below the floor of 0.5 reaches the last Iteration with a gain below r_end.
    """

    c: float
    a: float


@dataclass(frozen=True)
class Coefficients:
    """One parameter's schedule at index k: the magnitude c_k and the gain R_k = a_k / c_k²."""

    c: float
    r: float


@dataclass(frozen=True)
class PerturbedOptions:
    """The option values Dev and Base play one Perturbation with, in parameter order.

    An integer parameter's values are ints; a float parameter's are floats.
    """

    dev: tuple[int | float, ...]
    base: tuple[int | float, ...]


@dataclass(frozen=True)
class Schedule:
    """A test's parameters and the constants derived for them at creation."""

    parameters: tuple[Parameter, ...]
    constants: tuple[Constants, ...]
    alpha: float
    gamma: float
    # A, in Iterations: A-ratio · Iterations, kept as a float as in OpenBench. Fishtest
    # truncates it to a whole number of pairs, which changes the gain wherever
    # A-ratio · Iterations isn't whole. The gap shrinks as A grows: under 0.3% with the
    # default A-ratio at 1000 Iterations, but about 47% at k = 1 when A is 0.9.
    a_offset: float

    @classmethod
    def derive(cls, parameters: Sequence[Parameter], settings: Settings) -> Schedule:
        """The schedule for a new test. Raises ValueError for settings with none,
        including those whose numbers a float can't hold."""
        _check_settings(settings)
        for parameter in parameters:
            _check_parameter(parameter)
        iterations = settings.iterations
        a_offset = settings.a_ratio * iterations
        constants = []
        for parameter in parameters:
            try:
                constants.append(
                    Constants(
                        c=parameter.c_end * float(iterations) ** settings.gamma,
                        a=parameter.r_end
                        * parameter.c_end**2
                        * (a_offset + iterations) ** settings.alpha,
                    )
                )
            except ArithmeticError as error:
                raise _beyond_floats(parameter, iterations) from error
        schedule = cls(
            tuple(parameters), tuple(constants), settings.alpha, settings.gamma, a_offset
        )
        schedule._check_computable(iterations)
        return schedule

    def coefficients(self, k: int) -> tuple[Coefficients, ...]:
        """Each parameter's magnitude and gain at schedule index k, counting from 1."""
        if k < 1:
            msg = f"the schedule index k counts from 1, not {k}"
            raise ValueError(msg)
        return tuple(
            self._coefficients(parameter, constants, k)
            for parameter, constants in zip(self.parameters, self.constants, strict=True)
        )

    def _coefficients(self, parameter: Parameter, constants: Constants, k: int) -> Coefficients:
        c = constants.c / k**self.gamma
        if parameter.kind is ParameterKind.INT:
            c = max(c, _INT_FLOOR)
        a = constants.a / (self.a_offset + k) ** self.alpha
        return Coefficients(c, a / c**2)

    def _check_computable(self, iterations: int) -> None:
        """Raise ValueError for a parameter whose magnitude or gain a float can't hold at
        the first or the last Iteration, where c_k and a_k are at their extremes."""
        for parameter, constants in zip(self.parameters, self.constants, strict=True):
            for k in (1, iterations):
                try:
                    coefficients = self._coefficients(parameter, constants, k)
                except ArithmeticError as error:
                    raise _beyond_floats(parameter, iterations) from error
                if not all(
                    math.isfinite(value) and value > 0 for value in (coefficients.c, coefficients.r)
                ):
                    raise _beyond_floats(parameter, iterations)

    def update(
        self, theta: Sequence[float], *, k: int, signs: Sequence[Sign], wins: int, losses: int
    ) -> tuple[float, ...]:
        """θ after one finished Perturbation issued at k, from Dev's wins and losses.

        θ ← clip(θ + R_k · c_k · (W - L) · flip), kept as floats for every parameter.
        """
        self._check_lengths(theta=theta, signs=signs)
        result = wins - losses
        return tuple(
            _clip(value + coefficient.r * coefficient.c * result * sign, parameter)
            for value, sign, coefficient, parameter in zip(
                theta, signs, self.coefficients(k), self.parameters, strict=True
            )
        )

    def perturb(
        self, theta: Sequence[float], *, k: int, signs: Sequence[Sign], draws: Sequence[float]
    ) -> PerturbedOptions:
        """Dev's and Base's values for a Perturbation issued at k: θ ± c_k, Dev taking the sign.

        An integer parameter is rounded stochastically with its one uniform draw in
        [0, 1), shared by Dev and Base so they stay 2·c_k apart on average: each value
        is floor(value + draw). Then both are clipped to the bounds. A float parameter
        ignores its draw.
        """
        self._check_lengths(theta=theta, signs=signs, draws=draws)
        if any(not 0 <= draw < 1 for draw in draws):
            msg = "each rounding draw must lie in [0, 1)"
            raise ValueError(msg)
        dev: list[int | float] = []
        base: list[int | float] = []
        for value, sign, draw, coefficient, parameter in zip(
            theta, signs, draws, self.coefficients(k), self.parameters, strict=True
        ):
            plus, minus = value + coefficient.c * sign, value - coefficient.c * sign
            if parameter.kind is ParameterKind.INT:
                dev.append(_clip_int(math.floor(plus + draw), parameter))
                base.append(_clip_int(math.floor(minus + draw), parameter))
            else:
                dev.append(_clip(plus, parameter))
                base.append(_clip(minus, parameter))
        return PerturbedOptions(tuple(dev), tuple(base))

    def _check_lengths(self, **values: Sequence[object]) -> None:
        for name, sequence in values.items():
            if len(sequence) != len(self.parameters):
                msg = f"{name} has {len(sequence)} values for {len(self.parameters)} parameters"
                raise ValueError(msg)


def _check_settings(settings: Settings) -> None:
    if not all(
        math.isfinite(value) for value in (settings.alpha, settings.gamma, settings.a_ratio)
    ):
        msg = "alpha, gamma and the A-ratio must be finite numbers"
        raise ValueError(msg)
    if settings.iterations < 1:
        msg = "an SPSA test needs at least one Iteration"
        raise ValueError(msg)
    if min(settings.alpha, settings.gamma, settings.a_ratio) < 0:
        msg = "alpha, gamma and the A-ratio can't be negative"
        raise ValueError(msg)
    iterations = settings.iterations
    if not _finite_power(iterations, settings.gamma):
        msg = f"gamma is too large for {iterations} Iterations: N^gamma is beyond a float"
        raise ValueError(msg)
    if not _finite_power(settings.a_ratio * iterations + iterations, settings.alpha):
        msg = f"alpha is too large for {iterations} Iterations: (A + N)^alpha is beyond a float"
        raise ValueError(msg)


def _finite_power(base: float, exponent: float) -> bool:
    try:
        return math.isfinite(float(base) ** exponent)
    except OverflowError:
        return False


def _beyond_floats(parameter: Parameter, iterations: int) -> ValueError:
    return ValueError(
        f"{parameter.name}: c_end and r_end give a schedule too large or too small to "
        f"compute over {iterations} Iterations"
    )


def _check_parameter(parameter: Parameter) -> None:
    numbers = (
        parameter.start,
        parameter.minimum,
        parameter.maximum,
        parameter.c_end,
        parameter.r_end,
    )
    if not all(math.isfinite(value) for value in numbers):
        msg = f"{parameter.name}: the start, bounds, c_end and r_end must be finite numbers"
        raise ValueError(msg)
    if not parameter.minimum < parameter.maximum:
        msg = f"{parameter.name}: the minimum must be below the maximum"
        raise ValueError(msg)
    if not parameter.minimum <= parameter.start <= parameter.maximum:
        msg = f"{parameter.name}: the start must lie within the bounds"
        raise ValueError(msg)
    if parameter.c_end <= 0 or parameter.r_end <= 0:
        msg = f"{parameter.name}: c_end and r_end must be positive"
        raise ValueError(msg)
    bounds = (parameter.start, parameter.minimum, parameter.maximum)
    if parameter.kind is ParameterKind.INT and not all(
        float(value).is_integer() for value in bounds
    ):
        msg = f"{parameter.name}: an integer parameter needs whole start and bounds"
        raise ValueError(msg)


def _clip_int(value: int, parameter: Parameter) -> int:
    # The bounds of an integer parameter are whole, so this stays on a whole value.
    return int(_clip(value, parameter))


def _clip(value: float, parameter: Parameter) -> float:
    return float(min(max(value, parameter.minimum), parameter.maximum))
