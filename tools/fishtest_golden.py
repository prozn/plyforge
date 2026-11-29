"""Write the golden values for `plyforge.stats` by running Fishtest's own statistics code.

    uv run just stats-golden

This downloads `LLRcalc`, `stat_util`, `sprt` and `brownian` from Fishtest at a pinned
commit, checks their SHA-256, and runs them over the inputs in
`server/tests/data/stats_fixtures.json` (the worked examples from
`docs/research/sprt-elo-maths.md`). It writes the results, in the same layout plus ETA
cases, to `server/tests/data/fishtest_golden.json`. Commit that file; the tests compare
`plyforge.stats` against it.

Fishtest's code needs SciPy, which Plyforge does not depend on, so the recipe runs this
with `uv run --with scipy`. Fishtest has no live SPRT ETA: the ETA cases put Fishtest's
LLR and LLR drift and variance into the Brownian pass probability and expected duration
from Fishtest's SPRT calculator (`server/fishtest/static/js/sprt.js`).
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
    f"https://raw.githubusercontent.com/official-stockfish/fishtest/{COMMIT}/server/fishtest/stats/"
)
SHA256 = {
    "LLRcalc.py": "6e2cc30a55da03233e82d4ef97f1aa50118ce6732d11d8d3a756a656f5eecb94",
    "stat_util.py": "43fc43adfe5bbbc682520af0024cdef98a6bf71c1dc286cf70349eb71ae2793f",
    "sprt.py": "f638a60b2454fc5288e4dfc4b80c72989de8a28719919bcbe2ab963e68844313",
    "brownian.py": "50ce84c434becb6c61ec19f31f3f13a0280738b62d04e527da0ef40f7f5b4d15",
}
DATA = Path(__file__).resolve().parent.parent / "server" / "tests" / "data"
ALPHA = BETA = 0.05
# sprt.js: below this |h (A - B)| the LLR has no drift to speak of.
NO_DRIFT = 1e-6


def fetch_fishtest(into: Path) -> ModuleType:
    """Download the pinned stats modules as the package `fishtest.stats` and import it."""
    package = into / "fishtest" / "stats"
    package.mkdir(parents=True)
    (into / "fishtest" / "__init__.py").touch()
    (package / "__init__.py").touch()
    for name, digest in SHA256.items():
        with urllib.request.urlopen(BASE_URL + name, timeout=30) as response:  # noqa: S310  # a pinned https URL
            body = response.read()
        if hashlib.sha256(body).hexdigest() != digest:
            sys.exit(f"{name} does not match its pinned SHA-256")
        (package / name).write_bytes(body)
    sys.path.insert(0, str(into))
    return importlib.import_module("fishtest.stats")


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


def golden(fishtest: ModuleType, cases: dict) -> dict:
    llrcalc, stat_util = fishtest.LLRcalc, fishtest.stat_util
    llr = []
    for case in cases["llr"]:
        function = llrcalc.LLR_logistic if case["model"] == "logistic" else llrcalc.LLR_normalized
        llr.append({**case, "llr": function(case["elo0"], case["elo1"], case["pentanomial"])})

    elo = []
    for case in cases["elo"]:
        results = case["pentanomial"]
        value, error, los = stat_util.get_elo(results)
        # Fishtest's pentanomial nElo (http/template_helpers.py, _nelo_pentanomial_details).
        n, pdf = llrcalc.results_to_pdf(results)
        mean, var, skewness, exkurt = llrcalc.stats_ex(pdf)
        t = (mean - 0.5) / var**0.5
        var_t = max(1 - t * skewness + 0.25 * t**2 * (exkurt + 2), 0)
        coefficient = llrcalc.nelo_divided_by_nt / 2**0.5
        elo.append(
            {
                "pentanomial": results,
                "elo": value,
                "error": error,
                "los": los,
                "nelo": coefficient * t,
                "nelo_error": coefficient * stat_util.Phi_inv(0.975) * (var_t / n) ** 0.5,
            }
        )

    sprt_elo = []
    for case in cases["sprt_elo"]:
        result = stat_util.SPRT_elo(
            {"pentanomial": case["pentanomial"]},
            alpha=ALPHA,
            beta=BETA,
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
        "eta": [eta(fishtest, case) for case in ETA_CASES],
    }


def dump(data: dict) -> str:
    """JSON with one case per line, so a regenerated file diffs by case."""
    lines = ["{", f'  "source": {json.dumps(data["source"])},']
    tables = [key for key in data if key != "source"]
    for index, key in enumerate(tables):
        cases = ",\n".join(f"    {json.dumps(case)}" for case in data[key])
        comma = "," if index < len(tables) - 1 else ""
        lines.append(f'  "{key}": [\n{cases}\n  ]{comma}')
    lines.append("}")
    return "\n".join(lines) + "\n"


def main() -> None:
    cases = json.loads((DATA / "stats_fixtures.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        fishtest = fetch_fishtest(Path(tmp))
        importlib.import_module("fishtest.stats.stat_util")
        importlib.import_module("fishtest.stats.sprt")
        result = golden(fishtest, cases)
    (DATA / "fishtest_golden.json").write_text(dump(result))


if __name__ == "__main__":
    main()
