# Plyforge

A self-hosted chess engine testing service for a small team: an instance schedules engine-vs-engine games across contributed workers and reports the statistical outcome.

## Language

### Deployment

**Instance**:
One self-hosted Plyforge installation, serving one community's engines and workers.
_Avoid_: Server, site

**Worker**:
A machine contributed to an instance that plays games on its behalf.
_Avoid_: Client, node, agent

### Testing

**Test**:
Any unit of work an instance schedules across workers; one of SPRT, Fixed-games, or SPSA.
_Avoid_: Job, run, tune

**Fixed-games**:
A test that plays a set number of games and reports the Elo estimate, with no stopping rule.
_Avoid_: Fixed test, match

**SPRT**:
A test that plays games until a sequential probability ratio test accepts or rejects an Elo hypothesis.
_Avoid_: SSPA

**SPSA**:
A tuning run that adjusts engine parameters by simultaneous perturbation, playing games between perturbed variants.
_Avoid_: SSPA, tune (as a noun for the run)

**Pentanomial**:
Counting results per game pair (same opening, colours swapped) in five outcome buckets, rather than per game.
_Avoid_: Trinomial (for the per-game model)
