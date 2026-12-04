"""The SPSA schedule and update maths.

Every expected value is worked by hand from the formulas in `docs/research/spsa.md`
(§1.2, §1.3 and §3), with inputs chosen so the arithmetic comes out exact:

    c = c_end · N^gamma        a = r_end · c_end² · (A + N)^alpha        A = A-ratio · N
    c_k = c / k^gamma          R_k = a / (A + k)^alpha / c_k²
    θ ← clip(θ + R_k · c_k · (W - L) · sign)

The main worked example has N = 100 Iterations, alpha = gamma = 0.5 and A-ratio 0.21, so
A = 21. A parameter with c_end = 2 and r_end = 0.25 then has c = 2 · 10 = 20 and
a = 0.25 · 4 · √121 = 11. At k = 4: c_k = 20 / 2 = 10, a_k = 11 / √25 = 2.2 and
R_k = 2.2 / 100 = 0.022, so one unit of W - L moves θ by R_k · c_k = 0.22.
"""

import math

import pytest

from plyforge import spsa

TOLERANCE = 1e-12

WORKED = spsa.Settings(iterations=100, alpha=0.5, gamma=0.5, a_ratio=0.21)
FLOAT = spsa.Parameter(
    "Futility", spsa.ParameterKind.FLOAT, start=50, minimum=0, maximum=100, c_end=2, r_end=0.25
)


def test_creation_derives_the_constants_from_the_settings() -> None:
    schedule = spsa.Schedule.derive([FLOAT], WORKED)

    assert schedule.a_offset == pytest.approx(21, abs=TOLERANCE)
    [constants] = schedule.constants
    assert constants.c == pytest.approx(20, abs=TOLERANCE)
    assert constants.a == pytest.approx(11, abs=TOLERANCE)


def test_the_settings_default_to_fishtest_and_openbench_values() -> None:
    settings = spsa.Settings(iterations=1000)

    assert (settings.alpha, settings.gamma, settings.a_ratio) == (0.602, 0.101, 0.1)


@pytest.mark.parametrize(
    ("k", "c", "r"),
    [
        pytest.param(4, 10, 0.022, id="early"),
        # At the last Iteration the schedule lands on c_end and r_end: 11 / √121 / 2².
        pytest.param(100, 2, 0.25, id="last"),
    ],
)
def test_the_coefficients_at_k_give_the_magnitude_and_gain(k: int, c: float, r: float) -> None:
    schedule = spsa.Schedule.derive([FLOAT], WORKED)

    [coefficient] = schedule.coefficients(k)

    assert coefficient.c == pytest.approx(c, abs=TOLERANCE)
    assert coefficient.r == pytest.approx(r, abs=TOLERANCE)


@pytest.mark.parametrize(
    ("sign", "wins", "losses", "theta"),
    [
        # 50 + 0.22 · (3 - 1) · +1
        pytest.param(1, 3, 1, 50.44, id="plus-wins"),
        pytest.param(-1, 3, 1, 49.56, id="minus-wins"),
        # 50 + 0.22 · (1 - 4) · +1: the plus engine lost, so θ moves away from it.
        pytest.param(1, 1, 4, 49.34, id="plus-loses"),
        pytest.param(-1, 1, 4, 50.66, id="minus-loses"),
        pytest.param(1, 2, 2, 50, id="level"),
    ],
)
def test_the_update_moves_theta_by_the_signed_result(
    sign: spsa.Sign, wins: int, losses: int, theta: float
) -> None:
    schedule = spsa.Schedule.derive([FLOAT], WORKED)

    [updated] = schedule.update((50,), k=4, signs=(sign,), wins=wins, losses=losses)

    assert updated == pytest.approx(theta, abs=TOLERANCE)


@pytest.mark.parametrize(
    ("theta", "sign", "clipped"),
    [
        # 99.9 + 0.44 passes the maximum of 100.
        pytest.param(99.9, 1, 100, id="maximum"),
        # 0.1 - 0.44 passes the minimum of 0.
        pytest.param(0.1, -1, 0, id="minimum"),
    ],
)
def test_the_update_stays_within_the_bounds(theta: float, sign: spsa.Sign, clipped: float) -> None:
    schedule = spsa.Schedule.derive([FLOAT], WORKED)

    [updated] = schedule.update((theta,), k=4, signs=(sign,), wins=2, losses=0)

    assert updated == clipped
    assert type(updated) is float


@pytest.mark.parametrize("k", [1, 7, 50])
def test_with_gamma_and_alpha_zero_the_schedule_stays_at_c_end_and_r_end(k: int) -> None:
    # Fishtest's Autoselect: A = alpha = gamma = 0, so every k gives c = c_end and R = r_end.
    constant = spsa.Settings(iterations=50, alpha=0, gamma=0, a_ratio=0)
    parameter = spsa.Parameter(
        "Margin", spsa.ParameterKind.FLOAT, start=0, minimum=-10, maximum=10, c_end=3, r_end=0.5
    )
    schedule = spsa.Schedule.derive([parameter], constant)

    [coefficient] = schedule.coefficients(k)

    assert coefficient.c == pytest.approx(3, abs=TOLERANCE)
    assert coefficient.r == pytest.approx(0.5, abs=TOLERANCE)


@pytest.mark.parametrize(
    ("k", "r"),
    [
        # The worked settings with gamma = 0: c = c_end = 2 at every k, a = 11 as before,
        # so R_k = 11 / sqrt(21 + k) / 4.
        pytest.param(4, 0.55, id="early"),
        pytest.param(100, 0.25, id="last"),
    ],
)
def test_with_gamma_zero_the_magnitude_stays_at_c_end_while_the_gain_falls(
    k: int, r: float
) -> None:
    settings = spsa.Settings(iterations=100, alpha=0.5, gamma=0, a_ratio=0.21)
    schedule = spsa.Schedule.derive([FLOAT], settings)

    [coefficient] = schedule.coefficients(k)

    assert coefficient.c == pytest.approx(2, abs=TOLERANCE)
    assert coefficient.r == pytest.approx(r, abs=TOLERANCE)


@pytest.mark.parametrize(
    ("k", "r"),
    [
        # A-ratio 0.05 over 10 Iterations gives A = 0.5, kept fractional. With alpha = 1
        # and gamma = 0: c = c_end = 2, a = 0.25 · 4 · 10.5 = 10.5, R_k = 10.5 / (0.5 + k) / 4.
        # Truncating A to 0 would give 2.5 and 0.8333 instead.
        pytest.param(1, 1.75, id="first"),
        pytest.param(3, 0.75, id="third"),
    ],
)
def test_a_fractional_a_is_kept_rather_than_truncated(k: int, r: float) -> None:
    settings = spsa.Settings(iterations=10, alpha=1, gamma=0, a_ratio=0.05)
    schedule = spsa.Schedule.derive([FLOAT], settings)

    [coefficient] = schedule.coefficients(k)

    assert schedule.a_offset == pytest.approx(0.5, abs=TOLERANCE)
    assert coefficient.r == pytest.approx(r, abs=TOLERANCE)


# A constant schedule whose c_end of 0.25 falls below the integer floor of 0.5.
# a = r_end · c_end² = 2 · 0.0625 = 0.125, so with c_k floored at 0.5, R_k = 0.125 / 0.25.
CONSTANT = spsa.Settings(iterations=10, alpha=0, gamma=0, a_ratio=0)
INT = spsa.Parameter(
    "Reduction", spsa.ParameterKind.INT, start=10, minimum=0, maximum=20, c_end=0.25, r_end=2
)


def test_an_integer_parameter_floors_its_magnitude_at_one_half() -> None:
    schedule = spsa.Schedule.derive([INT], CONSTANT)

    [coefficient] = schedule.coefficients(1)

    assert coefficient.c == pytest.approx(0.5, abs=TOLERANCE)
    assert coefficient.r == pytest.approx(0.5, abs=TOLERANCE)


def test_an_integer_parameter_updates_with_the_floored_magnitude_and_keeps_fractions() -> None:
    schedule = spsa.Schedule.derive([INT], CONSTANT)

    # 10 + R_k · c_k · 1 = 10 + 0.5 · 0.5; the unfloored 0.25 would give a_k / 0.25 = 0.5.
    [updated] = schedule.update((10,), k=1, signs=(1,), wins=1, losses=0)

    assert updated == pytest.approx(10.25, abs=TOLERANCE)


def test_a_float_parameter_has_no_floor() -> None:
    parameter = spsa.Parameter(
        "Scale", spsa.ParameterKind.FLOAT, start=1, minimum=0, maximum=2, c_end=0.25, r_end=2
    )
    schedule = spsa.Schedule.derive([parameter], CONSTANT)

    [coefficient] = schedule.coefficients(1)

    assert coefficient.c == pytest.approx(0.25, abs=TOLERANCE)
    assert coefficient.r == pytest.approx(2, abs=TOLERANCE)


@pytest.mark.parametrize(
    ("theta", "sign", "dev", "base"),
    [
        # θ ± c_k with c_k = 10 at k = 4, Dev taking the sign.
        pytest.param(50, 1, 60, 40, id="plus"),
        pytest.param(50, -1, 40, 60, id="minus"),
        pytest.param(50.37, 1, 60.37, 40.37, id="fraction"),
        pytest.param(95, 1, 100, 85, id="clipped"),
    ],
)
def test_a_float_perturbation_is_theta_plus_and_minus_c_unrounded(
    theta: float, sign: spsa.Sign, dev: float, base: float
) -> None:
    schedule = spsa.Schedule.derive([FLOAT], WORKED)

    perturbation = schedule.perturb((theta,), k=4, signs=(sign,), draws=(0.9,))

    assert perturbation.dev == pytest.approx((dev,), abs=TOLERANCE)
    assert perturbation.base == pytest.approx((base,), abs=TOLERANCE)


@pytest.mark.parametrize(
    ("theta", "sign", "draw", "dev", "base"),
    [
        # floor(10.25 + 0.5 + 0.3) = 11 and floor(10.25 - 0.5 + 0.3) = 10.
        pytest.param(10.25, 1, 0.3, 11, 10, id="draw-rounds-up"),
        # floor(10.85) = 10 and floor(9.85) = 9: the same draw moves both down.
        pytest.param(10.25, 1, 0.1, 10, 9, id="draw-rounds-down"),
        pytest.param(10.25, -1, 0.3, 10, 11, id="minus"),
        # floor(19.9 + 0.5 + 0.9) = 21 is clipped to the maximum of 20.
        pytest.param(19.9, 1, 0.9, 20, 20, id="maximum"),
        # floor(0 - 0.5 + 0) = -1 is clipped to the minimum of 0.
        pytest.param(0, -1, 0, 0, 0, id="minimum"),
    ],
)
def test_an_integer_perturbation_rounds_dev_and_base_with_one_shared_draw(
    theta: float, sign: spsa.Sign, draw: float, dev: int, base: int
) -> None:
    schedule = spsa.Schedule.derive([INT], CONSTANT)

    perturbation = schedule.perturb((theta,), k=1, signs=(sign,), draws=(draw,))

    assert perturbation.dev == (dev,)
    assert perturbation.base == (base,)
    assert all(type(value) is int for value in perturbation.dev + perturbation.base)


def test_each_parameter_takes_its_own_sign_and_draw() -> None:
    schedule = spsa.Schedule.derive([FLOAT, INT], WORKED)

    # INT under the worked settings: c = 0.25 · 10 = 2.5, and at k = 4 c_k = 1.25.
    # floor(10 - 1.25 + 0.6) = 9 and floor(10 + 1.25 + 0.6) = 11.
    perturbation = schedule.perturb((50, 10), k=4, signs=(1, -1), draws=(0.2, 0.6))

    assert perturbation.dev == pytest.approx((60, 9), abs=TOLERANCE)
    assert perturbation.base == pytest.approx((40, 11), abs=TOLERANCE)


def bounded(
    kind: spsa.ParameterKind = spsa.ParameterKind.FLOAT, **changes: float
) -> spsa.Parameter:
    fields = {"start": 5, "minimum": 0, "maximum": 10, "c_end": 1, "r_end": 0.1} | changes
    return spsa.Parameter("P", kind, **fields)


@pytest.mark.parametrize(
    ("parameter", "settings", "message"),
    [
        pytest.param(FLOAT, spsa.Settings(iterations=0), "Iteration", id="no-iterations"),
        pytest.param(FLOAT, spsa.Settings(iterations=10, alpha=-0.1), "negative", id="alpha"),
        pytest.param(FLOAT, spsa.Settings(iterations=10, gamma=-0.1), "negative", id="gamma"),
        pytest.param(FLOAT, spsa.Settings(iterations=10, a_ratio=-0.1), "negative", id="a-ratio"),
        pytest.param(FLOAT, spsa.Settings(iterations=10, alpha=math.nan), "finite", id="nan"),
        pytest.param(FLOAT, spsa.Settings(iterations=10, gamma=math.inf), "finite", id="inf"),
        pytest.param(bounded(start=math.nan), WORKED, "finite", id="nan-start"),
        pytest.param(bounded(c_end=math.inf), WORKED, "finite", id="inf-c"),
        pytest.param(bounded(minimum=10, maximum=0), WORKED, "below", id="empty-bounds"),
        pytest.param(bounded(start=11), WORKED, "within", id="start-outside"),
        pytest.param(bounded(c_end=0), WORKED, "positive", id="no-c"),
        pytest.param(bounded(r_end=0), WORKED, "positive", id="no-r"),
        pytest.param(
            bounded(spsa.ParameterKind.INT, maximum=10.5), WORKED, "whole", id="fractional"
        ),
        # 100^200 and 121^200 are beyond a float; so are 1e200² and 1e-200² as a divisor.
        pytest.param(FLOAT, spsa.Settings(iterations=100, gamma=200), "gamma", id="huge-gamma"),
        pytest.param(FLOAT, spsa.Settings(iterations=100, alpha=200), "alpha", id="huge-alpha"),
        pytest.param(bounded(c_end=1e200), WORKED, "compute", id="huge-c-end"),
        pytest.param(bounded(c_end=1e-200), WORKED, "compute", id="tiny-c-end"),
    ],
)
def test_creation_refuses_settings_with_no_sensible_schedule(
    parameter: spsa.Parameter, settings: spsa.Settings, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        spsa.Schedule.derive([parameter], settings)


def test_theta_signs_and_draws_need_one_value_per_parameter() -> None:
    schedule = spsa.Schedule.derive([FLOAT, INT], WORKED)

    with pytest.raises(ValueError, match="signs has 1 values for 2 parameters"):
        schedule.update((50, 10), k=4, signs=(1,), wins=1, losses=0)
    with pytest.raises(ValueError, match="draws has 1 values for 2 parameters"):
        schedule.perturb((50, 10), k=4, signs=(1, 1), draws=(0.5,))


def test_the_schedule_counts_from_one() -> None:
    schedule = spsa.Schedule.derive([FLOAT], WORKED)

    with pytest.raises(ValueError, match="k"):
        schedule.coefficients(0)


@pytest.mark.parametrize("draw", [-0.1, 1.0])
def test_a_rounding_draw_lies_in_the_unit_interval(draw: float) -> None:
    schedule = spsa.Schedule.derive([INT], CONSTANT)

    with pytest.raises(ValueError, match="draw"):
        schedule.perturb((10,), k=1, signs=(1,), draws=(draw,))
