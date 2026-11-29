# Pentanomial SPRT and Elo maths

Research for [issue #4](https://github.com/prozn/plyforge/issues/4). Question: how do Fishtest and OpenBench compute the pentanomial SPRT LLR, the Elo models (logistic vs normalised), error bars, and the accept/reject bounds? What can be estimated for an ETA? Exact formulas, reference code and test fixtures are collected below so Plyforge can reproduce them.

## Sources (pinned)

All claims below cite these exact commits. Abbreviations are used in the citations.

| Abbrev | Repo | Commit |
| --- | --- | --- |
| **FT** | [official-stockfish/fishtest](https://github.com/official-stockfish/fishtest) | [`ea59d0c`](https://github.com/official-stockfish/fishtest/tree/ea59d0c793613882480198bf5402401054046ad7) |
| **OB** | [AndyGrant/OpenBench](https://github.com/AndyGrant/OpenBench) | [`8b53673`](https://github.com/AndyGrant/OpenBench/tree/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c) |
| **FC** | [Disservin/fastchess](https://github.com/Disservin/fastchess) | [`07fc150`](https://github.com/Disservin/fastchess/tree/07fc150ac666f0c4e590810d63bce4d280ef8d2e) |

Key files:

- FT [`server/fishtest/stats/LLRcalc.py`](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/stats/LLRcalc.py): the MLE and LLR maths.
- FT [`server/fishtest/stats/stat_util.py`](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/stats/stat_util.py): bounds, the stop rule, overshoot correction, Elo and error bars for fixed-games tests.
- FT [`server/fishtest/stats/sprt.py`](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/stats/sprt.py) and [`brownian.py`](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/stats/brownian.py): the median-unbiased Elo estimate and confidence interval shown for SPRT tests.
- FT [`server/fishtest/http/template_helpers.py`](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/http/template_helpers.py): nElo ± error bar on the test page.
- FT [`server/fishtest/static/js/sprt.js`](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/static/js/sprt.js): the SPRT calculator (pass probability and expected duration).
- FT [`server/fishtest/util.py#L433-L474`](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/util.py#L433-L474): `remaining_hours`, the ETA heuristic.
- OB [`OpenBench/stats.py`](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/stats.py): all of OpenBench's statistics (175 lines).
- FC [`app/src/matchmaking/sprt/sprt.cpp`](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/matchmaking/sprt/sprt.cpp), [`elo/elo_pentanomial.cpp`](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/matchmaking/elo/elo_pentanomial.cpp), [`app/tests/sprt_test.cpp`](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/tests/sprt_test.cpp): an independent C++ port with unit-test values.

The theory comes from Michel Van den Bergh's notes, which the code cites by URL (the `cantate.be` and `hardy.uhasselt.be` hosts serve the same documents):

- *support_MLE_multinomial.pdf* (Proposition 1.1): the MLE with a fixed expectation. Cited at FT `LLRcalc.py#L60-L65`.
- *normalized_elo_practical.pdf* (§4.1 MLE with a fixed t-value, §4.2 closed-form approximation). Cited at FT `LLRcalc.py#L80-L85`, `#L243-L252`; OB `stats.py#L54`; FC `sprt.cpp#L247-L251`.
- *GSPRT_approximation.pdf*: the Brownian-motion drift and variance of the LLR. Cited at FT `LLRcalc.py#L165-L209`.
- *sprta.pdf*: SPRT pass probability and expected duration. Cited at FT `sprt.js#L1-L4`.
- Siegmund, *Sequential Analysis*, Corollary 8.33: the overshoot correction. Cited at FT `stat_util.py#L223-L228`.

I took the formulas from the code, which is the behaviour Plyforge has to match. I did not re-derive them from the PDFs.

## 1. Data representation

**Pentanomial** = counts of game pairs, where both games in a pair use the same opening with colours reversed, indexed by the pair score in half-points:

| index | 0 | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- | --- |
| pair outcome | LL | LD+DL | LW+WL+DD | DW+WD | WW |
| score aᵢ on [0,1] | 0 | 0.25 | 0.5 | 0.75 | 1 |

(FT `LLRcalc.py#L14-L19`; OB `stats.py#L64-L66`; FC `sprt.cpp#L121-L137`, where WL and DD are summed into one cell *before* regularisation.)

**Trinomial** = `[L, D, W]` with aᵢ = 0, 0.5, 1.

**Regularisation.** Any zero count is replaced by `1e-3` before the pdf is built (FT `LLRcalc.py#L216-L231`; OB `stats.py#L57` uses `max(1e-3, x)`; FC `sprt.cpp#L73-L76`). Then

```
N  = Σ cᵢ                          (pairs, or games for trinomial; includes the 1e-3s)
p̂ᵢ = cᵢ / N
aᵢ = i / (k-1)                     (k = 3 or 5)
μ̂  = Σ p̂ᵢ aᵢ                       (mean score per game, since a pair's mean equals the per-game mean)
σ̂² = Σ p̂ᵢ (aᵢ − μ̂)²                (variance of one *pair's* average score for pentanomial)
```

## 2. Elo scales

| Scale | Definition | Code |
| --- | --- | --- |
| **Logistic Elo** | `L(e) = 1/(1+10^(−e/400))`, so `e = −400·log10(1/s − 1)`, where s is clamped to `[1e-3, 1−1e-3]` | FT `stat_util.py#L23-L31`, `LLRcalc.py#L212-L213`; OB `stats.py#L161-L163` |
| **Normalised Elo (nElo)** | `nElo = (800/ln10) · nt`, `nt = (μ − ½)/σ_game`. The constant `800/ln 10 = 347.43558552260146`. For pentanomial, `σ_game = √2·σ̂_pair`; for trinomial, `σ_game = σ̂`. | FT `LLRcalc.py#L21`, `#L253-L264`; FC `elo_pentanomial.cpp#L22-L24` |
| **BayesElo** (legacy, trinomial only) | `P(win) = 1/(1+10^((−e+d)/400))`, `P(loss) = 1/(1+10^((e+d)/400))`, where drawelo `d = 200·log10((1−pL)/pL · (1−pW)/pW)` is estimated from the sample | FT `stat_util.py#L71-L100`; OB `stats.py#L91-L100` |

Pentanomial t-value: the code works with `t = (μ − ½)/σ̂_pair = √2 · nt`, so the SPRT bounds are converted with `t₀,₁ = √2 · nElo₀,₁ / (800/ln10)` (FT `LLRcalc.py#L275-L283`; OB `stats.py#L60-L62`; FC `sprt.cpp#L135-L136`).

nElo is defined so that a given nElo difference needs roughly the same number of games to resolve whatever the draw rate or book. That is why Fishtest's form defaults to `elo_model = "normalized"` (FT `templates/tests_run.html.j2#L6`). OpenBench *always* uses normalised Elo for pentanomial SPRTs and BayesElo for trinomial ones (OB `utils.py#L581-L589`). Pentanomial is used whenever reverse-colour pairs are played (OB `create_workload.py#L300-L301`).

## 3. SPRT bounds and stop rule

Wald bounds (FT `stat_util.py#L181-L182`; OB `create_workload.py#L179-L180`; FC `sprt.cpp#L22-L23`):

```
lower = ln( β / (1−α) )        upper = ln( (1−β) / α )
```

With α = β = 0.05: **lower = −2.944438979166440, upper = +2.944438979166440**. Fishtest hard-codes α = β = 0.05 (FT `views_run.py#L558-L565`). OpenBench takes the user's `test_confidence` string `"[β, α]"` (OB `create_workload.py#L177-L178`; note that β comes first).

Stop rule:

- **OpenBench:** `passed = LLR > upper`, `failed = LLR < lower`, both strict (OB `utils.py#L592-L594`).
- **fastchess:** `LLR >= upper` → H1, `LLR <= lower` → H0 (FC `sprt.cpp#L313-L321`).
- **Fishtest:** strict inequalities with an **overshoot correction** (FT `stat_util.py#L266-L308`). The LLR is updated only every `batch_size` pairs (FT `views_run.py#L549-L565`: `2·max(1, int(0.5 + 16/tc_ratio))` games, so about 16 pairs at single-threaded STC). Fishtest tracks the running minimum and maximum of the LLR:
  - when a new LLR falls below the running minimum `ref0`: `δ = LLR − ref0; m0 += δ; sq0 += δ²; ref0 = LLR` (and symmetrically `m1`, `sq1`, `ref1` for new maxima)
  - `o0 = −sq0/(2·m0)`, `o1 = sq1/(2·m1)` (0 if m = 0)
  - rejected if `LLR < lower + o0`; accepted if `LLR > upper − o1`.

  The correction compensates for discrete jumps past the boundary (Siegmund 8.33). If samples are lost or a batch is out of step, the overshoot data is discarded and the plain bounds are used.

Fishtest's standard bounds (nElo): STC `[0, 2]`, LTC `[0.5, 2.5]`, non-regression `[−1.75, 0.25]` (FT `templates/tests_run.html.j2#L375-L378`).

## 4. The LLR: generalised (GSPRT) form

Both hypotheses are composite (any distribution with the right score or t-value), so the LLR is the *generalised* LLR: the log ratio of the two maximum-likelihood distributions that satisfy H1 and H0 respectively, evaluated on the observed data:

```
LLR = N · Σᵢ p̂ᵢ · ( ln p₁ᵢ − ln p₀ᵢ )
```

(FT `LLRcalc.py#L130-L149`, `#L234-L240`, `#L271-L285`; OB `stats.py#L69-L72`; FC `sprt.cpp#L237-L241`, `#L306-L310`.)

### 4a. Logistic model: fixed expectation (FT `LLRcalc.LLR_logistic`)

`s₀ = L(elo0)`, `s₁ = L(elo1)`. For each `s`, the MLE `p` with `Σ pᵢaᵢ = s` is (Prop 1.1, FT `LLRcalc.py#L54-L71`):

```
pᵢ = p̂ᵢ / (1 + θ·(aᵢ − s))
where θ solves  Σ p̂ᵢ (aᵢ − s) / (1 + θ(aᵢ − s)) = 0
on the open interval ( −1/max(aᵢ−s), −1/min(aᵢ−s) )
```

Fishtest finds θ with Brent's method on `[lo+1e-9, hi−1e-9]` (FT `LLRcalc.py#L24-L46`). fastchess uses the ITP method (FC `sprt.cpp#L160-L242`). Note that in the logistic model the Elo bounds are logistic Elo and are **not** scaled by the sample variance.

### 4b. Normalised model: fixed t-value (FT `LLRcalc.LLR_normalized`, OB `PentanomialSPRT`)

For each target `t*` (t₀ or t₁; ref = ½), iterate from a uniform `p` (§4.1, FT `LLRcalc.py#L74-L104`; OB `stats.py#L139-L158`; FC `sprt.cpp#L252-L304`):

```
repeat up to 10 times:
    μ, σ² = mean, variance of current p
    φᵢ = aᵢ − ½ − t*·σ·(1 + ((μ − aᵢ)/σ)²) / 2
    θ  solves  Σ p̂ᵢ φᵢ / (1 + θ φᵢ) = 0     on ( −1/max φ, −1/min φ )
    pᵢ ← p̂ᵢ / (1 + θ φᵢ)
    stop if max |Δpᵢ| < 1e-9   (fastchess: 1e-4)
```

OpenBench's `PentanomialSPRT` is a copy of this code (OB `stats.py#L21-L22`, `#L52-L72`), so for pentanomial data **Fishtest-normalised, OpenBench and fastchess-normalised compute the same LLR**.

### 4c. Closed-form approximations (useful as cross-checks)

- Normalised (§4.2; FT `LLRcalc.py#L243-L268`), with `nt = (μ̂−½)/σ_game`, `games = 2N` for pentanomial:
  `LLR ≈ (games/2) · ln( (1 + (nt−nt₀)²) / (1 + (nt−nt₁)²) )`
- Expectation / logistic (FT `LLRcalc.py#L165-L175`, `LLR_alt2`):
  `LLR ≈ N · (s₁ − s₀)(2μ̂ − s₀ − s₁) / (2σ̂²)`

These agree with the exact forms to 3–4 significant figures at realistic sample sizes (see the fixtures).

### 4d. Legacy trinomial BayesElo (OB `TrinomialSPRT`, FT `LLRlegacy`)

Estimate drawelo from the sample, build `P₀ = bayeselo_to_proba(elo0, d)` and `P₁` likewise, then `LLR = Σ cᵢ ln(P₁ᵢ/P₀ᵢ)`. OpenBench returns 0 if any of L, D or W is zero (OB `stats.py#L33-L50`). Fishtest instead converts BayesElo bounds to logistic and uses 4a (FT `stat_util.py#L241-L247`).

## 5. Elo estimates and error bars

### 5a. Fixed-games tests (and OpenBench everywhere)

**Fishtest `get_elo`** (FT `stat_util.py#L52-L68`; used for non-SPRT tests at `rundb.py#L1712-L1721`). The input is regularised, z = Φ⁻¹(0.975) = 1.959963984540054:

```
se    = σ̂ / √N
elo   = L⁻¹(μ̂)
elo95 = ( L⁻¹(μ̂ + z·se) − L⁻¹(μ̂ − z·se) ) / 2        (shown as elo ± elo95)
LOS   = Φ( (μ̂ − ½) / se )
```

For pentanomial input, Fishtest's internal per-game bookkeeping reduces to exactly this per-pair form (FT `stat_util.py#L34-L49`).

**OpenBench `Elo`** (OB `stats.py#L74-L88`): the same formula, but **not regularised** and using **Student-t** quantiles `t.ppf(0.975, N−1)`. It returns `(lower, elo, upper)` and displays `elo ± max(upper−elo, elo−lower)` (OB `templatetags/mytags.py#L81-L82`, `#L102-L105`). OpenBench shows this same logistic Elo ± bar for SPRT tests too, with no unbiasing.

**Fishtest pentanomial nElo** (FT `template_helpers.py#L127-L156`): a delta-method interval that accounts for the uncertainty in σ:

```
t      = (μ̂ − ½)/σ̂                          (pair-level t)
skew   = m₃/σ̂³,  exkurt = m₄/σ̂⁴ − 3
var_t  = max( 1 − t·skew + ¼·t²·(exkurt + 2), 0 )
nElo   = (800/ln10)/√2 · t
± 95%  = (800/ln10)/√2 · z · √(var_t / N)
```

Fishtest also shows `PairsRatio = (c₃+c₄)/(c₀+c₁)` (FT `template_helpers.py#L181-L186`).

**fastchess nElo** (FC `elo_pentanomial.cpp#L9-L24`): `nElo = (μ̂−½)/√(2σ̂²) · 800/ln10`, with the error bar from pushing `μ̂ ± z·σ̂/√N` through the same map while σ̂ is held fixed. This equals `(800/ln10)/√2 · z/√N`, the Fishtest form with `var_t = 1`. The two agree closely when t is small. fastchess does not regularise its Elo inputs.

### 5b. SPRT tests: Fishtest's median-unbiased estimate

The plain MLE Elo of a *stopped* SPRT is biased: tests stop early when they happen to be lucky. Fishtest shows a **median-unbiased Elo and confidence interval** instead (FT `stat_util.py#L120-L154`; `sprt.py`; shown at `views.py#L2703-L2735`). The method:

1. Approximate the LLR by Brownian motion with per-unit (pair) drift and variance (FT `LLRcalc.py#L194-L209`, `LLR_drift_variance_alt2`):
   `μ_LLR(s) = (s − (s₀+s₁)/2)(s₁−s₀)/σ̂²`, `σ²_LLR = (s₁−s₀)²/σ̂²`.
   In the normalised model `sᵢ = ntᵢ·σ_game + ½` (FT `sprt.py#L31-L38`).
2. Set the "time" `T = N` and the position `y = N·μ_LLR(μ̂)`. If y is outside `[lower, upper]`, clamp it to the bound and rescale `T = bound/slope` (FT `sprt.py#L62-L78`).
3. `outcome_prob(elo)` is the probability that a Brownian motion with drift `μ_LLR(L(elo))` produces an outcome *worse* than the observed (T, y). It is computed with an eigenfunction series, or with Siegmund's approximation when convergence would be slow (FT `brownian.py`).
4. `elo = root of outcome_prob(elo) = 0.5`; `ci = roots at 1 − p/2 and p/2` (p = 0.05); `LOS = outcome_prob(0)`. The roots are found with Brent's method on an expanding bracket (FT `sprt.py#L91-L132`).

The returned Elo and interval are **logistic Elo even when the test uses the normalised model**, because `outcome_prob` maps elo with `L()` (FT `sprt.py#L84`). The reported LLR is replaced by the exact GSPRT value (FT `stat_util.py#L147-L151`). Upstream warns that this is accurate only for small Elo differences (FT `sprt.py#L17-L18`).

## 6. ETA: what can be estimated

What the sources implement:

1. **SPRT calculator** (FT `sprt.js#L16-L63`), the classic Wald/Brownian result for a test with a known true Elo:
   ```
   h = (2·L(elo) − s₀ − s₁) / (s₁ − s₀)          (= 2μ_LLR/σ²_LLR)
   P(pass) = (1 − e^(−h·lower)) / (e^(−h·upper) − e^(−h·lower))
   E[LLR-time] = (2/h)·(upper·P + lower·(1−P))   → divide by w² = (s₁−s₀)²/σ²_game to get games
   (if |h·(lower−upper)| < 1e-6: P = −lower/(upper−lower), T = −lower·upper)
   ```
   The calculator takes a draw ratio and an RMS bias: `σ²_game = (1−draw_ratio)/4 − (L(rms_bias)−½)²` (FT `sprt.js#L32-L35`).
2. **Fishtest's live `remaining_hours`** (FT `util.py#L433-L474`) is a heuristic. Expected games are `played·|bound|/max(0.1, |LLR|)`, where the bound is the one on the LLR's current side (overshoot-corrected), blended with a prior of 95 000 games. The blend weight is `t = BetaCDF(1,15)(pairs/2 632 036)`, which is tied to Fishtest's default book size. The result is capped at `num_games` and converted to hours using `estimate_game_duration(tc)` (68 moves, a 0.92 factor; `util.py#L335`) × threads.
3. **OpenBench** has no SPRT ETA.

For Plyforge, a principled live estimate follows from the same Brownian model, started from the *current* LLR `x`. Shift the bounds `A = lower − x`, `B = upper − x`, plug in the drift from step 5b at `s = μ̂`, and apply the formula in (1). This gives P(pass) and the expected remaining pairs. It is a plug-in estimate: it ignores the uncertainty in μ̂, so early in a test it is overconfident, and it should be displayed with a caveat or smoothed toward a prior, as Fishtest does. The simplest fallback is linear extrapolation, `remaining ≈ N·(bound/LLR − 1)`.

## 7. Worked examples (test fixtures)

These values come from an independent re-implementation of the formulas above (Python + SciPy brentq). They are not output from the upstream code, which was not run. The re-implementation was validated against all nine fastchess unit-test values (table 7a). Inputs are pentanomial `[LL, LD, DD+WL, DW, WW]` unless noted; α = β = 0.05.

### 7a. Upstream unit-test values (fastchess, ±1%), reproduced

FC `app/tests/sprt_test.cpp`. The fastchess `Stats(ll, ld, wl, dd, wd, ww)` arguments are folded into five cells as `[ll, ld, wl+dd, wd, ww]`; trinomial `Stats(w, l, d)` becomes `[L, D, W]`.

| Data | Model | Bounds | Expected | Reproduced |
| --- | --- | --- | --- | --- |
| tri W/L/D 36433/36027/68692 | normalized | [0, 2] | 0.92 | 0.923293 |
| tri W/L/D 10871/10650/20431 | normalized | [−1.75, 0.25] | 2.30 | 2.297500 |
| tri W/L/D 21404/21184/40708 | logistic | [0.5, 2.5] | −1.57 | −1.571889 |
| tri W/L/D 57433/57030/106593 | logistic | [0, 2] | −2.59 | −2.593024 |
| tri W/L/D 68965/68526/128429 | BayesElo | [0, 2] | −1.26 | −1.262155 |
| penta [365, 16618, 36229, 16974, 390] | normalized | [0, 2] | 2.25 | 2.250368 |
| penta [127, 4883, 10712, 5150, 104] | normalized | [−1.75, 0.25] | 3.01 | 3.010154 |
| penta [223, 9863, 21279, 10037, 246] | logistic | [0.5, 2.5] | −3.07 | −3.074126 |
| penta [871, 26175, 55983, 26678, 821] | logistic | [0, 2] | −4.98 | −4.978673 |

### 7b. LLR fixtures

| Pentanomial | Pairs | Bounds | Logistic LLR | Normalised LLR | Normalised §4.2 approx |
| --- | --- | --- | --- | --- | --- |
| [10789, 19328, 33806, 19402, 10543] ¹ | 93868 | [−3, 1] | **2.131068** | 0.300870 | 0.300905 |
| same | | [0, 2] | −8.348209 | −6.070429 | −6.070283 |
| [39, 2226, 31451, 2412, 40] ² | 36168 | logistic [0.2, 0.9] | **2.162543** | — | — |
| same | | normalised [0.764, 3.439] | — | **2.162941** | 2.162843 |
| [39, 8843, 26675, 9240, 44] ³ | 44841 | [0.5, 2.5] | 0.555517 | **2.941675** | 2.941877 |
| same | | [0, 2] | 4.173967 | 3.684561 | 3.684724 |
| [20, 150, 600, 200, 30] | 1000 | [0, 2] | 1.342432 | 0.733966 | 0.735674 |
| same | | [0.5, 2.5] | 1.283652 | 0.717509 | 0.719305 |
| [0, 30, 120, 45, 5] (zero cell → 1e-3) | 200.001 | [0, 2] | 0.612696 | 0.297459 | 0.288922 |

¹ The unit-test input in FT `stat_util.py#L314-L322` (no expected value is given there).
² FT `stat_util.py#L429-L444`. Logistic [0.2, 0.9] and normalised [0.764, 3.439] are intended as the same test expressed on two scales, and the LLRs agree (2.1625 vs 2.1629).
³ OB `stats.py#L168-L172` (no expected value is given there). The OB-style trinomial BayesElo LLR for `(L, D, W) = (22569, 44137, 22976)` with [0.5, 2.5] is **0.975772**.

The pentanomial LLR differs sharply between models: with [0.5, 2.5], fixture ³ is 0.56 logistic vs 2.94 normalised. Plyforge must store which model a test's bounds use.

### 7c. Elo and error-bar fixtures (95%)

| Pentanomial | Fishtest `get_elo` (logistic) | OpenBench `Elo` (lo, elo, hi) | LOS | Fishtest nElo ± | fastchess nElo ± |
| --- | --- | --- | --- | --- | --- |
| [10789, 19328, 33806, 19402, 10543] | −0.773577 ± 1.277580 | (−2.051184, −0.773577, 0.504009) | 0.117659 | −0.951629 ± 1.571623 | −0.951629 ± 1.571624 |
| [39, 2226, 31451, 2412, 40] | 0.902981 ± 0.662531 | (0.240431, 0.902981, 1.565538) | 0.996222 | 3.450800 ± 2.531240 | 3.450800 ± 2.531892 |
| [39, 8843, 26675, 9240, 44] | 1.576763 ± 1.030314 | (0.546435, 1.576763, 2.607119) | 0.998648 | 3.479956 ± 2.274069 | 3.479956 ± 2.273892 |
| [20, 150, 600, 200, 30] | 12.165215 ± 7.960477 | (4.201478, 12.165215, 20.141751) | 0.998642 | 23.292669 ± 15.247445 | 23.292669 ± 15.226756 |
| [0, 30, 120, 45, 5] | 21.741212 ± 16.394381 | (5.297510, 21.743065, 38.286578) | 0.995445 | 45.304270 ± 33.347567 | 45.309121 ± 34.048062 |

The last row shows how regularisation and the error-bar method diverge on small or sparse samples. Trinomial `(L, D, W) = (22569, 44137, 22976)` gives `get_elo` = 1.576763 ± 1.620469. Compare 1.576763 ± 1.030314 from the pentanomial counts of the same games (fixture ³): pairing narrows the bar by about 36%.

### 7d. SPRT median-unbiased Elo (Fishtest `SPRT_elo`, logistic output)

| Pentanomial | Model, bounds | Elo | 95% CI | LOS | LLR |
| --- | --- | --- | --- | --- | --- |
| [39, 2226, 31451, 2412, 40] | logistic [0.2, 0.9] | 0.865183 | [0.168307, 1.540599] | 0.992002 | 2.162543 |
| [39, 2226, 31451, 2412, 40] | normalised [0.764, 3.439] | 0.865160 | [0.168271, 1.540583] | 0.991999 | 2.162941 |
| [39, 8843, 26675, 9240, 44] | normalised [0.5, 2.5] | 1.427255 | [0.338641, 2.487388] | 0.994561 | 2.941675 |
| [10789, 19328, 33806, 19402, 10543] | logistic [−3, 1] | −0.992537 | [−3.488492, 1.488586] | 0.188035 | 2.131068 |

Compare 7c: for the same data, the SPRT estimate shrinks the naive 1.577 to 1.427 in row 3.

### 7e. ETA example

`[20, 150, 600, 200, 30]`, normalised [0, 2]: μ̂ = 0.5175, σ̂²_pair = 0.03406875, s₀ = 0.5, s₁ = 0.50150262, drift = 7.3871e-4 per pair, σ²_LLR = 6.6274e-5 per pair, h = 22.29. The current LLR is 0.733966. The plug-in Brownian estimate gives P(pass) ≈ 1.000 and E[remaining] ≈ **2992 pairs**; linear extrapolation gives 3012 pairs.

## 8. Recommendations for Plyforge

- **SPRT model:** use the pentanomial GSPRT with **normalised Elo** bounds as the default, as Fishtest's form and OpenBench pentanomial tests both do. Optionally support logistic bounds. Drop BayesElo and the trinomial SPRT unless reverse pairs can be disabled.
- **Port** `secular` + `MLE_t_value` + `MLE_expected` (about 60 lines). Use a bracketed root finder (Brent or ITP), keep the `1e-3` regularisation, and keep the 1e-9 interval margin.
- **Bounds:** `ln(β/(1−α))`, `ln((1−β)/α)`. Decide whether to adopt Fishtest's overshoot correction. It only matters when the LLR is updated in batches, and it needs strict batch accounting.
- **Display:** for fixed-games tests, show logistic Elo ± (normal, regularised) and Fishtest's nElo ± with `var_t`. For SPRT tests, show the median-unbiased Elo and CI (§5b), which is better than OpenBench's naive Elo. Store the raw counts; everything else is derived.
- **Tests:** use tables 7a–7d as fixtures at tolerances of 1e-4 (LLR) and 1e-3 (Elo).
- **ETA:** use the Brownian estimate (§6), smoothed toward a prior early on, × measured seconds per pair from worker throughput.
