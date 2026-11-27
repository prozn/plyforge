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

### Engines

**Engine**:
A chess engine registered on the instance, made up of its source repository, how to build it and its default test settings.
_Avoid_: Engine config, engine family

**Build profile**:
One way of compiling an engine, such as a release or tuning build.
_Avoid_: Build config, variant, preset

**Revision**:
The exact commit one side of a test plays, given as a branch, tag or commit hash and pinned to one commit when the test is created.
_Avoid_: Branch, version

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

**Batch**:
A run of game pairs from one test, leased to one worker until a deadline; pairs it doesn't finish go back to the test.
_Avoid_: Job, task, workload

**Iteration**:
One game pair in an SPSA test; the unit its schedule, run length and history are counted in.
_Avoid_: Step

**Perturbation**:
One set of signs nudging each SPSA parameter up or down, shared by a fixed number of game pairs and applied as one update.
_Avoid_: Flip set

**Pentanomial**:
Counting results per game pair (same opening, colours swapped) in five outcome buckets, rather than per game.
_Avoid_: Trinomial (for the per-game model)

**Dev**:
The side of a test carrying the change being measured.
_Avoid_: New, patch

**Base**:
The side of a test that Dev is measured against.
_Avoid_: Old, master, reference

**Network**:
A weights file belonging to one engine, identified by its content hash; one is the engine's default.
_Avoid_: Net (in formal text), NNUE file

**Preset**:
A named set of default test settings on an engine, applied on top of the engine's defaults when creating a test.
_Avoid_: Template, profile

**Reference NPS**:
The search speed that time controls are scaled to, so a test plays at the same effective strength on fast and slow workers.
_Avoid_: Scale NPS, base NPS
