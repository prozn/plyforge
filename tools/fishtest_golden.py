"""Write the golden values for `plyforge.stats` by running Fishtest's own statistics code.

    uv run just stats-golden

This downloads `LLRcalc`, `stat_util`, `sprt`, `brownian` and the test page's
`http/template_helpers` (for nElo) from Fishtest at a pinned commit, checks their
SHA-256, and runs them over the inputs in `server/tests/data/stats_fixtures.json` (the
worked examples from `docs/research/sprt-elo-maths.md`) plus the extra cases below. It
writes the results to `server/tests/data/fishtest_golden.json`. Commit that file; the
tests compare `plyforge.stats` against it.

Fishtest's code needs SciPy and MarkupSafe, which Plyforge does not depend on, so the
recipe runs this with `uv run --with`. `template_helpers` also imports the web app's
`fishtest.util`; only names the nElo helper doesn't use come from it, so a stub stands in.

Fishtest has no Python for a live SPRT ETA. The ETA cases are the one place this script
transcribes a formula: Fishtest's LLR, drift and variance go into the pass probability
and expected duration from its SPRT calculator (`server/fishtest/static/js/sprt.js`).
The golden file says so in `eta_source`.
"""

import hashlib
import importlib
import json
import math
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

COMMIT = "ea59d0c793613882480198bf5402401054046ad7"
BASE_URL = (
    f"https://raw.githubusercontent.com/official-stockfish/fishtest/{COMMIT}/server/fishtest/"
)
SHA256 = {
    "stats/LLRcalc.py": "6e2cc30a55da03233e82d4ef97f1aa50118ce6732d11d8d3a756a656f5eecb94",
    "stats/stat_util.py": "43fc43adfe5bbbc682520af0024cdef98a6bf71c1dc286cf70349eb71ae2793f",
    "stats/sprt.py": "f638a60b2454fc5288e4dfc4b80c72989de8a28719919bcbe2ab963e68844313",
    "stats/brownian.py": "50ce84c434becb6c61ec19f31f3f13a0280738b62d04e527da0ef40f7f5b4d15",
    "http/template_helpers.py": "f65808dcb5bd36422985b7ac931509f16dc4288b34495e0d7ce9364e06aed2b3",
}
# The names template_helpers imports from the web app's fishtest.util.
UTIL_NAMES = [
    "diff_url",
    "display_residual",
    "format_bounds",
    "format_date",
    "format_group",
    "format_results",
    "format_time_ago",
    "is_active_sprt_ltc",
    "tests_repo",
    "worker_name",
]
DATA = Path(__file__).resolve().parent.parent / "server" / "tests" / "data"
ALPHA = BETA = 0.05
# sprt.js: below this |h (A - B)| the LLR has no drift to speak of.
NO_DRIFT = 1e-6


def fetch_fishtest(into: Path) -> tuple[ModuleType, ModuleType]:
    """Download the pinned modules into a `fishtest` package; import stats and helpers."""
    root = into / "fishtest"
    for package in (root, root / "stats", root / "http"):
        package.mkdir(parents=True, exist_ok=True)
        (package / "__init__.py").touch()
    (root / "util.py").write_text("".join(f"{name} = None\n" for name in UTIL_NAMES))
    for name, digest in SHA256.items():
        with urllib.request.urlopen(BASE_URL + name, timeout=30) as response:  # noqa: S310  # a pinned https URL
            body = response.read()
        if hashlib.sha256(body).hexdigest() != digest:
            sys.exit(f"{name} does not match its pinned SHA-256")
        (root / name).write_bytes(body)
    sys.path.insert(0, str(into))
    for module in ("LLRcalc", "stat_util", "sprt"):
        importlib.import_module(f"fishtest.stats.{module}")
    return (
        importlib.import_module("fishtest.stats"),
        importlib.import_module("fishtest.http.template_helpers"),
    )


def scores(llrcalc: ModuleType, pdf: list, model: str, elo0: float, elo1: float) -> list[float]:
    """The per-game scores of H0 and H1, as `fishtest.stats.sprt` maps them."""
    if model == "logistic":
        return [llrcalc.L_(elo) for elo in (elo0, elo1)]
    _, var = llrcalc.stats(pdf)
    sigma_pg = (2 * var) ** 0.5
    return [elo / llrcalc.nelo_divided_by_nt * sigma_pg + 0.5 for elo in (elo0, elo1)]


def eta(fishtest: ModuleType, case: dict) -> dict:
    """Pass probability and expected remaining pairs from the current LLR (sprt.js)."""
    llrcalc = fishtest.LLRcalc
    results = case["pentanomial"]
    llr_function = llrcalc.LLR_logistic if case["model"] == "logistic" else llrcalc.LLR_normalized
    llr = llr_function(case["elo0"], case["elo1"], results)
    _, pdf = llrcalc.results_to_pdf(results)
    s0, s1 = scores(llrcalc, pdf, case["model"], case["elo0"], case["elo1"])
    drift, variance = llrcalc.LLR_drift_variance_alt2(pdf, s0, s1, None)
    lower = math.log(BETA / (1 - ALPHA)) - llr
    upper = math.log((1 - BETA) / ALPHA) - llr
    h = 2 * drift / variance
    if abs(h * (lower - upper)) < NO_DRIFT:
        probability = -lower / (upper - lower)
        pairs = -lower * upper / variance
    else:
        probability = (1 - math.exp(-h * lower)) / (math.exp(-h * upper) - math.exp(-h * lower))
        pairs = (upper * probability + lower * (1 - probability)) / drift
    return {**case, "pass_probability": probability, "remaining_pairs": pairs}


ETA_CASES = [
    {"pentanomial": [20, 150, 600, 200, 30], "model": "normalized", "elo0": 0, "elo1": 2},
    {"pentanomial": [39, 8843, 26675, 9240, 44], "model": "normalized", "elo0": 0.5, "elo1": 2.5},
    {"pentanomial": [127, 4883, 10712, 5150, 104], "model": "normalized", "elo0": 0, "elo1": 2},
    {"pentanomial": [20, 150, 600, 200, 30], "model": "logistic", "elo0": 0, "elo1": 5},
    {"pentanomial": [20, 150, 600, 200, 30], "model": "normalized", "elo0": 20, "elo1": 30},
]

# Beyond the research tables. The SPRT outcome probability jumps where Fishtest switches
# from its series to Siegmund's approximation, so it can cross a quantile more than once:
# here plain bisection finds a different upper limit (1.97883) from Fishtest's (1.98006).
SPRT_ELO_CASES = [
    {
        "pentanomial": [1, 10, 20000, 10, 0],
        "model": "logistic",
        "elo0": -3,
        "elo1": -1,
        "alpha": 0.05,
        "beta": 0.01,
    },
]


def golden(fishtest: ModuleType, helpers: ModuleType, cases: dict) -> dict:
    llrcalc, stat_util = fishtest.LLRcalc, fishtest.stat_util
    llr = []
    for case in cases["llr"]:
        function = llrcalc.LLR_logistic if case["model"] == "logistic" else llrcalc.LLR_normalized
        llr.append({**case, "llr": function(case["elo0"], case["elo1"], case["pentanomial"])})

    elo = []
    for case in cases["elo"]:
        results = case["pentanomial"]
        value, error, los = stat_util.get_elo(results)
        # The nElo ± the test page shows for a pentanomial run.
        nelo = helpers._nelo_pentanomial_details(results)  # Fishtest has no public nElo function
        elo.append(
            {
                "pentanomial": results,
                "elo": value,
                "error": error,
                "los": los,
                "nelo": nelo["nelo5"],
                "nelo_error": nelo["nelo5_delta"],
            }
        )

    sprt_elo = []
    for case in cases["sprt_elo"] + SPRT_ELO_CASES:
        result = stat_util.SPRT_elo(
            {"pentanomial": case["pentanomial"]},
            alpha=case.get("alpha", ALPHA),
            beta=case.get("beta", BETA),
            elo0=case["elo0"],
            elo1=case["elo1"],
            elo_model=case["model"],
        )
        sprt_elo.append(
            {
                **case,
                "elo": result["elo"],
                "ci": result["ci"],
                "los": result["LOS"],
                "llr": result["LLR"],
            }
        )

    return {
        "source": f"official-stockfish/fishtest@{COMMIT} server/fishtest/stats, "
        "run by tools/fishtest_golden.py",
        "llr": llr,
        "elo": elo,
        "sprt_elo": sprt_elo,
        "eta_source": "Fishtest's LLR and LLR_drift_variance_alt2 in the pass probability "
        "and expected duration transcribed from server/fishtest/static/js/sprt.js",
        "eta": [eta(fishtest, case) for case in ETA_CASES],
    }


def dump(data: dict) -> str:
    """JSON with one case per line, so a regenerated file diffs by case."""
    entries = []
    for key, value in data.items():
        if isinstance(value, str):
            entries.append(f'  "{key}": {json.dumps(value)}')
        else:
            cases = ",\n".join(f"    {json.dumps(case)}" for case in value)
            entries.append(f'  "{key}": [\n{cases}\n  ]')
    return "{\n" + ",\n".join(entries) + "\n}\n"


def main() -> None:
    cases = json.loads((DATA / "stats_fixtures.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        fishtest, helpers = fetch_fishtest(Path(tmp))
        result = golden(fishtest, helpers, cases)
    (DATA / "fishtest_golden.json").write_text(dump(result))


if __name__ == "__main__":
    main()
