"""The statistics of a test, computed from its pentanomial counts.

A port of Fishtest's `LLRcalc`, `stat_util`, `sprt` and `brownian` modules
(official-stockfish/fishtest@ea59d0c, `server/fishtest/stats/`) to the standard
library. `docs/research/sprt-elo-maths.md` gives the formulas and their sources.

Every function is pure. A pentanomial is the count of finished game pairs by Dev's
points: LL, LD, WL+DD, WD, WW. Before any maths, a zero count becomes 1e-3, as in
Fishtest, so no input needs special cases.

Elo bounds and estimates are in the model the caller names: logistic Elo, or
normalised Elo (nElo), whose scale is the same number of games to resolve whatever the
draw rate. The median-unbiased SPRT estimate is logistic Elo whatever the model, as in
Fishtest.
"""

import enum
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from statistics import NormalDist

# Normalised Elo per unit of per-game t-value: 800 / ln 10.
NELO_PER_NT = 800 / math.log(10)
_OUTCOMES = 5
# Stands in for a zero count, in pairs.
_PSEUDOCOUNT = 1e-3
# How close to 0 or 1 a score may come before it is turned into Elo.
_SCORE_CLAMP = 1e-3
_NORMAL = NormalDist()
_Z975 = _NORMAL.inv_cdf(0.975)

# Fishtest's numerical choices, kept so results match it.
_SECULAR_MARGIN = 1e-9
_MLE_TOLERANCE = 1e-9
_MLE_ITERATIONS = 10
_SERIES_CUTOFF = 1e-9
# Below this sigma2 t / width^2, or above this |gamma width|, the series converges
# slowly and Siegmund's approximation is used instead.
_SLOW_SERIES_TIME = 1e-2
_SLOW_SERIES_DRIFT = 15
_OVERFLOW_DRIFT = 30
_NO_DRIFT = 1e-8
# Above this gamma times a bound, e^(2 gamma bound) Phi(z) is taken asymptotically.
_ASYMPTOTIC_TAIL = 5
_ELO_LIMIT = 1000
_FIRST_BRACKET = 30
# In the ETA, below this |h (A - B)| the LLR is taken to have no drift.
_ETA_NO_DRIFT = 1e-6

type Pentanomial = Sequence[int]
# A discrete distribution as (value, probability) pairs.
type _Pdf = list[tuple[float, float]]


class EloModel(enum.StrEnum):
    LOGISTIC = "logistic"
    NORMALIZED = "normalized"


def wald_bounds(alpha: float = 0.05, beta: float = 0.05) -> tuple[float, float]:
    """The LLR bounds of an SPRT: below the first it fails, above the second it passes."""
    return math.log(beta / (1 - alpha)), math.log((1 - beta) / alpha)


@dataclass(frozen=True)
class Sprt:
    """An SPRT's hypotheses H0: Elo = elo0 and H1: Elo = elo1, and its error rates.

    alpha is the chance of passing at elo0, beta of failing at elo1.
    """

    elo0: float
    elo1: float
    model: EloModel = EloModel.NORMALIZED
    alpha: float = 0.05
    beta: float = 0.05

    @property
    def bounds(self) -> tuple[float, float]:
        return wald_bounds(self.alpha, self.beta)


@dataclass(frozen=True)
class Estimate:
    """A value with the half-width of its 95% confidence interval: value ± error."""

    value: float
    error: float


@dataclass(frozen=True)
class Elo(Estimate):
    """Logistic Elo ± its 95% error, and the likelihood of superiority."""

    los: float


@dataclass(frozen=True)
class SprtElo:
    """The median-unbiased Elo of an SPRT, its 95% interval, LOS and exact LLR."""

    elo: float
    ci: tuple[float, float]
    los: float
    llr: float


@dataclass(frozen=True)
class Eta:
    """Where an SPRT is heading: the chance it passes and the pairs it still needs."""

    pass_probability: float
    remaining_pairs: float


class _NoSignChange(ValueError):
    pass


def _brent_try(
    pre: tuple[float, float], cur: tuple[float, float], blk: tuple[float, float]
) -> float:
    """Brent's interpolated step from the current point: secant or inverse quadratic."""
    (xpre, fpre), (xcur, fcur), (xblk, fblk) = pre, cur, blk
    if xpre == xblk:
        return -fcur * (xcur - xpre) / (fcur - fpre)
    dpre = (fpre - fcur) / (xpre - xcur)
    dblk = (fblk - fcur) / (xblk - xcur)
    return -fcur * (fblk * dblk - fpre * dpre) / (dblk * dpre * (fblk - fpre))


def _brentq(f: Callable[[float], float], xa: float, xb: float) -> float:
    """A root of f in [xa, xb], where f(xa) and f(xb) differ in sign.

    A port of SciPy's `brentq` (scipy/optimize/Zeros/brentq.c) with its default
    tolerances, so roots agree with Fishtest's to the last few bits.
    """
    xtol, rtol, max_iterations = 2e-12, 4 * 2.220446049250313e-16, 100
    xpre, xcur = xa, xb
    xblk = fblk = spre = scur = 0.0
    fpre, fcur = f(xpre), f(xcur)
    if fpre == 0:
        return xpre
    if fcur == 0:
        return xcur
    if math.copysign(1, fpre) == math.copysign(1, fcur):
        raise _NoSignChange
    for _ in range(max_iterations):
        if fpre != 0 and fcur != 0 and math.copysign(1, fpre) != math.copysign(1, fcur):
            xblk, fblk = xpre, fpre
            spre = scur = xcur - xpre
        if abs(fblk) < abs(fcur):
            xpre, xcur, xblk = xcur, xblk, xcur
            fpre, fcur, fblk = fcur, fblk, fcur
        delta = (xtol + rtol * abs(xcur)) / 2
        sbis = (xblk - xcur) / 2
        if fcur == 0 or abs(sbis) < delta:
            return xcur
        stry = None
        if abs(spre) > delta and abs(fcur) < abs(fpre):
            stry = _brent_try((xpre, fpre), (xcur, fcur), (xblk, fblk))
        if stry is not None and 2 * abs(stry) < min(abs(spre), 3 * abs(sbis) - delta):
            spre, scur = scur, stry
        else:
            spre = scur = sbis
        xpre, fpre = xcur, fcur
        xcur += scur if abs(scur) > delta else math.copysign(delta, sbis)
        fcur = f(xcur)
    return xcur


def _pdf(pentanomial: Pentanomial) -> tuple[float, _Pdf]:
    """The regularised pair count and the empirical distribution of pair scores."""
    if len(pentanomial) != _OUTCOMES:
        raise ValueError("a pentanomial has five counts")
    counts = [count or _PSEUDOCOUNT for count in pentanomial]
    n = sum(counts)
    return n, [(i / (_OUTCOMES - 1), count / n) for i, count in enumerate(counts)]


def _mean_var(pdf: _Pdf) -> tuple[float, float]:
    mean = sum(p * a for a, p in pdf)
    return mean, sum(p * (a - mean) ** 2 for a, p in pdf)


def _secular(pdf: _Pdf) -> float:
    """Solve sum_i p_i a_i / (1 + x a_i) = 0 for x."""
    values = [a for a, _ in pdf]
    lo, hi = min(values), max(values)
    if lo * hi >= 0:
        raise ValueError("the secular equation needs values either side of zero")
    return _brentq(
        lambda x: sum(p * a / (1 + x * a) for a, p in pdf),
        -1 / hi + _SECULAR_MARGIN,
        -1 / lo - _SECULAR_MARGIN,
    )


def _mle_expected(pdf: _Pdf, s: float) -> _Pdf:
    """The most likely distribution with expected score s, given the observed one."""
    x = _secular([(a - s, p) for a, p in pdf])
    return [(a, p / (1 + x * (a - s))) for a, p in pdf]


def _mle_t_value(pdf: _Pdf, ref: float, t: float) -> _Pdf:
    """The most likely distribution with t-value (mean - ref) / sigma = t."""
    mle = [(a, 1 / len(pdf)) for a, _ in pdf]
    for _ in range(_MLE_ITERATIONS):
        previous = mle
        mean, var = _mean_var(mle)
        sigma = math.sqrt(var)
        shifted = [(a - ref - t * sigma * (1 + ((mean - a) / sigma) ** 2) / 2, p) for a, p in pdf]
        x = _secular(shifted)
        mle = [(a, p / (1 + x * phi)) for (a, p), (phi, _) in zip(pdf, shifted, strict=True)]
        if (
            max(abs(p0 - p1) for (_, p0), (_, p1) in zip(previous, mle, strict=True))
            < _MLE_TOLERANCE
        ):
            break
    return mle


def _logistic_score(elo: float) -> float:
    return 1 / (1 + 10 ** (-elo / 400))


def counts_agree(pentanomial: Sequence[int], wins: int, losses: int, draws: int) -> bool:
    """Whether Dev's game counts could come from these pairs: LL, LD, WL+DD, WD and WW
    leave at least so many wins, losses and draws, and the same points."""
    ll, ld, middle, wd, ww = pentanomial
    return (
        wins + losses + draws == 2 * sum(pentanomial)
        and wins >= 2 * ww + wd
        and losses >= 2 * ll + ld
        and draws >= ld + wd
        and 2 * wins + draws == ld + 2 * middle + 3 * wd + 4 * ww
    )


def llr(pentanomial: Pentanomial, sprt: Sprt) -> float:
    """The generalised log-likelihood ratio of H1 against H0."""
    n, pdf = _pdf(pentanomial)
    hypotheses = (sprt.elo0, sprt.elo1)
    if sprt.model is EloModel.LOGISTIC:
        pdf0, pdf1 = (_mle_expected(pdf, _logistic_score(elo)) for elo in hypotheses)
    else:
        # The pair-level t-value is sqrt(2) times the per-game one.
        t0, t1 = (math.sqrt(2) * elo / NELO_PER_NT for elo in hypotheses)
        pdf0, pdf1 = (_mle_t_value(pdf, 0.5, t) for t in (t0, t1))
    return n * sum(
        p * (math.log(p1) - math.log(p0))
        for (_, p), (_, p0), (_, p1) in zip(pdf, pdf0, pdf1, strict=True)
    )


def _logistic_elo(score: float) -> float:
    score = min(max(score, _SCORE_CLAMP), 1 - _SCORE_CLAMP)
    return -400 * math.log10(1 / score - 1)


def elo(pentanomial: Pentanomial) -> Elo:
    """Logistic Elo ± 95% and LOS, under a normal approximation (Fishtest's `get_elo`)."""
    n, pdf = _pdf(pentanomial)
    mean, var = _mean_var(pdf)
    se = math.sqrt(var / n)
    error = (_logistic_elo(mean + _Z975 * se) - _logistic_elo(mean - _Z975 * se)) / 2
    return Elo(_logistic_elo(mean), error, los=_NORMAL.cdf((mean - 0.5) / se))


def nelo(pentanomial: Pentanomial) -> Estimate:
    """Normalised Elo ± 95%, whose error allows for the uncertainty in sigma.

    Fishtest's pentanomial nElo (`http/template_helpers.py`), a delta-method interval
    using the skewness and excess kurtosis of the pair scores.
    """
    n, pdf = _pdf(pentanomial)
    mean, var = _mean_var(pdf)
    m3 = sum(p * (a - mean) ** 3 for a, p in pdf)
    m4 = sum(p * (a - mean) ** 4 for a, p in pdf)
    skewness, exkurt = m3 / var**1.5, m4 / var**2 - 3
    t = (mean - 0.5) / math.sqrt(var)
    var_t = max(1 - t * skewness + t**2 * (exkurt + 2) / 4, 0)
    per_t = NELO_PER_NT / math.sqrt(2)
    return Estimate(per_t * t, per_t * _Z975 * math.sqrt(var_t / n))


def _scores(pdf: _Pdf, sprt: Sprt) -> tuple[float, float]:
    """The expected per-game scores under H0 and H1."""
    if sprt.model is EloModel.LOGISTIC:
        return _logistic_score(sprt.elo0), _logistic_score(sprt.elo1)
    _, var = _mean_var(pdf)
    sigma_game = math.sqrt(2 * var)
    return (
        sprt.elo0 / NELO_PER_NT * sigma_game + 0.5,
        sprt.elo1 / NELO_PER_NT * sigma_game + 0.5,
    )


def _llr_drift_variance(pdf: _Pdf, s0: float, s1: float, s: float) -> tuple[float, float]:
    """Per-pair drift and variance of the LLR when the true score is s (Brownian model)."""
    _, var = _mean_var(pdf)
    return (s - (s0 + s1) / 2) * (s1 - s0) / var, (s1 - s0) ** 2 / var


def _u(n: int, gamma: float, a: float, y: float) -> float:
    """A primitive of e^(gamma y) sin(n pi y / A), times 2/A e^(-gamma y)."""
    return (
        2 * a * gamma * math.sin(math.pi * n * y / a)
        - 2 * math.pi * n * math.cos(math.pi * n * y / a)
    ) / (a**2 * gamma**2 + math.pi**2 * n**2)


@dataclass(frozen=True)
class _Brownian:
    """Brownian motion from 0 with drift mu and variance sigma2, absorbed at a < 0 < b."""

    a: float
    b: float
    mu: float
    sigma2: float

    def outcome_cdf(self, t: float, y: float) -> float:
        """The probability that the path passes to the right of (t, y)."""
        width = self.b - self.a
        gamma = self.mu / self.sigma2
        if (
            self.sigma2 * t / width**2 < _SLOW_SERIES_TIME
            or abs(gamma * width) > _SLOW_SERIES_DRIFT
        ):
            return self._siegmund(t, y)
        return self._series(t, y)

    def _series(self, t: float, y: float) -> float:
        mu, sigma2 = self.mu, self.sigma2
        width = self.b - self.a
        x = -self.a
        y -= self.a
        gamma = mu / sigma2
        lambda_1 = (math.pi / width) ** 2 * sigma2 / 2 + mu**2 / sigma2 / 2
        t0 = math.exp(-lambda_1 * t - x * gamma + y * gamma)
        total = 0.0
        n = 1
        while True:
            lambda_n = (n * math.pi / width) ** 2 * sigma2 / 2 + mu**2 / sigma2 / 2
            t1 = math.exp(-(lambda_n - lambda_1) * t)
            t3 = _u(n, gamma, width, y)
            total += t1 * t3 * math.sin(n * math.pi * x / width)
            if abs(t0 * t1 * t3) <= _SERIES_CUTOFF:
                break
            n += 1
        if gamma * width > _OVERFLOW_DRIFT:
            pre = math.exp(-2 * gamma * x)
        elif abs(gamma * width) < _NO_DRIFT:
            pre = (width - x) / width
        else:
            pre = (1 - math.exp(2 * gamma * (width - x))) / (1 - math.exp(2 * gamma * width))
        return pre + t0 * total

    def _siegmund(self, t: float, y: float) -> float:
        """Siegmund's approximation, for when the series would converge slowly."""
        denom = math.sqrt(t * self.sigma2)
        offset = self.mu * t
        gamma = self.mu / self.sigma2
        z = (y - offset) / denom
        za = (-y + offset + 2 * self.a) / denom
        zb = (y - offset - 2 * self.b) / denom
        return _NORMAL.cdf(z) + self._tail(za, gamma * self.a) - self._tail(zb, gamma * self.b)

    @staticmethod
    def _tail(z: float, gamma_bound: float) -> float:
        """e^(2 gamma bound) Phi(z), by Phi's asymptotic expansion when that would overflow."""
        if gamma_bound >= _ASYMPTOTIC_TAIL:
            return (
                -math.exp(-(z**2) / 2 + 2 * gamma_bound)
                / math.sqrt(2 * math.pi)
                * (1 / z - 1 / z**3)
            )
        return math.exp(2 * gamma_bound) * _NORMAL.cdf(z)


def sprt_elo(pentanomial: Pentanomial, sprt: Sprt) -> SprtElo:
    """The median-unbiased logistic Elo of an SPRT and its 95% interval.

    A stopped SPRT's plain Elo is biased, since tests stop early when they are lucky.
    This models the LLR as Brownian motion and finds the Elo values at which the
    observed outcome is the median, 2.5th and 97.5th percentile (Fishtest's `SPRT_elo`).
    Upstream warns it is accurate only for small Elo differences.
    """
    n, pdf = _pdf(pentanomial)
    lower, upper = sprt.bounds
    s0, s1 = _scores(pdf, sprt)
    mean, _ = _mean_var(pdf)
    slope, _ = _llr_drift_variance(pdf, s0, s1, mean)
    # Where the LLR's path ends, pulled back onto a bound it has passed.
    t, y = n, n * slope
    if y < lower:
        t, y = lower / slope, lower
    elif y > upper:
        t, y = upper / slope, upper

    def outcome_prob(elo: float) -> float:
        """The chance a test at this Elo does worse: fails faster or passes slower."""
        drift, variance = _llr_drift_variance(pdf, s0, s1, _logistic_score(elo))
        return _Brownian(lower, upper, drift, variance).outcome_cdf(t, y)

    def elo_quantile(p: float) -> float:
        """The Elo at which a worse outcome than the observed one has probability 1 - p.

        p = 0.5 gives the median-unbiased estimate; p = 0.025 and 0.975 the 95% interval.
        """
        middle, delta = (sprt.elo0 + sprt.elo1) / 2, sprt.elo1 - sprt.elo0
        widths = _FIRST_BRACKET
        while True:
            lo = max(middle - widths * delta, -_ELO_LIMIT)
            hi = min(middle + widths * delta, _ELO_LIMIT)
            try:
                return _brentq(lambda elo: outcome_prob(elo) - (1 - p), lo, hi)
            except _NoSignChange:
                if lo > -_ELO_LIMIT or hi < _ELO_LIMIT:
                    widths *= 2
                    continue
                return hi if outcome_prob(lo) - (1 - p) > 0 else lo

    return SprtElo(
        elo=elo_quantile(0.5),
        ci=(elo_quantile(0.025), elo_quantile(0.975)),
        los=outcome_prob(0),
        llr=llr(pentanomial, sprt),
    )


def eta(pentanomial: Pentanomial, sprt: Sprt, current_llr: float | None = None) -> Eta:
    """The chance an SPRT passes and the pairs it still needs, from its current LLR.

    The LLR is taken as Brownian motion with the drift and variance of the observed
    score, and the classic SPRT pass probability and expected duration (Fishtest's SPRT
    calculator) are applied from where it is now. This is a plug-in estimate: it ignores
    the uncertainty in the observed score, so it is overconfident early in a test.
    Pass `current_llr` when it is already worked out for these counts.
    """
    current = llr(pentanomial, sprt) if current_llr is None else current_llr
    lower, upper = sprt.bounds
    if current <= lower:
        return Eta(pass_probability=0.0, remaining_pairs=0.0)
    if current >= upper:
        return Eta(pass_probability=1.0, remaining_pairs=0.0)
    _, pdf = _pdf(pentanomial)
    mean, _ = _mean_var(pdf)
    s0, s1 = _scores(pdf, sprt)
    drift, variance = _llr_drift_variance(pdf, s0, s1, mean)
    to_lower, to_upper = lower - current, upper - current
    h = 2 * drift / variance
    if abs(h * (to_lower - to_upper)) < _ETA_NO_DRIFT:
        probability = -to_lower / (to_upper - to_lower)
        return Eta(probability, -to_lower * to_upper / variance)
    # (1 - e^(-hA)) / (e^(-hB) - e^(-hA)), rescaled so no exponent is positive.
    if h > 0:
        probability = math.expm1(h * to_lower) / math.expm1(h * (to_lower - to_upper))
    else:
        far = math.exp(h * (to_upper - to_lower))
        probability = (math.exp(h * to_upper) - far) / (1 - far)
    pairs = (to_upper * probability + to_lower * (1 - probability)) / drift
    return Eta(probability, pairs)
