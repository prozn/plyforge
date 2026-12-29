# Plyforge

A self-hosted chess engine testing service for a small team: an instance schedules engine-vs-engine games across contributed workers and reports the statistical outcome.

## Language

### Deployment

**Instance**:
One self-hosted Plyforge installation, serving one community's engines and workers.
_Avoid_: Server, site

**Public view**:
The read-only view of an instance that people without an active account see when an admin switches it on; it shows what a member sees, minus private details.
_Avoid_: Guest mode, anonymous access

**Worker**:
A machine contributed to an instance that plays games on its behalf.
_Avoid_: Client, node, agent

**Worker token**:
A secret a member creates to connect their workers; any number of workers may share one, and revoking it disconnects them all.
_Avoid_: API key, worker key

**API token**:
A secret a member creates so scripts can use the instance as them, either read-only or with their full role.
_Avoid_: API key, personal access token

**Capabilities**:
What a worker reports it can do (its operating system, CPU features, compilers, cores, memory and tablebase access), used to decide which tests it may be given.
_Avoid_: Specs, system info

**Core class**:
A worker's physical cores of one speed, such as the P-cores or E-cores of a hybrid CPU; a CPU whose cores can't be told apart is one class. A worker plays on its fastest class unless told otherwise.
_Avoid_: Core type, cluster

**Disabled worker**:
A worker that an approver or its owner has stopped from receiving any work on the instance until it is re-enabled.
_Avoid_: Blocked worker, banned worker

**Engine pin**:
An Engine an admin restricts a worker to; a pinned worker plays only tests of the Engines it is pinned to.
_Avoid_: Focus, only list

**Blocked**:
Of a worker, shut out of one Test or Datagen run (after a failed build, a failed or mismatched Bench, an NPS factor over the instance's limit on a test played on time, too many Time forfeits on one, a Chunk that fails the instance's checks, or a file such as a Book whose hash doesn't match or that the instance lacks) until it restarts or someone retries it; other work is unaffected.
_Avoid_: Disabled (which applies to the whole instance)

### People

**Account**:
A person's identity on an instance, with a username, role, status and sign-in methods.

**Member**:
A person with an active account on an instance; can create tests and engines and run workers.
_Avoid_: User (when the role is meant), contributor

**Approver**:
A member who moderates the instance's work: controls anyone's tests, sets priority and throughput, edits any engine and disables workers.
_Avoid_: Moderator, reviewer

**Admin**:
An approver who also manages the instance's people and settings.
_Avoid_: Superuser, owner (of the instance)

**Owner**:
A member allowed to edit a given engine; whoever registers an engine owns it and may add co-owners.
_Avoid_: Maintainer, author

**Leaderboard**:
The page ranking every member by the Test games their workers finished over the last 30 days, beside their CPU-hours (Datagen runs included), tests and Engines; each member's row opens their user page.
_Avoid_: Users list, contributors page

**Invite**:
A single-use link from an admin that lets one person join with a chosen role, and the Datagen permission if the admin includes it, without waiting for approval.
_Avoid_: Invitation code, referral

**Audit log**:
The instance-wide record of who changed what and when, which approvers and admins read; it records a credential being set, never its value, and keeps a snapshot of each deleted test.
_Avoid_: Activity feed, event log

**History**:
The collapsed section of a Test's or Datagen run's page listing its audit entries: its creation, pauses and resumes, edits, workers Blocked and let back, how it Ended, such as with a Verdict, and its PGNs or Training data being deleted. It includes what its author and the instance did, which the audit log leaves out.
_Avoid_: Timeline, changelog (and not the results history behind the charts)

### Engines

**Engine**:
A chess engine registered on the instance, made up of its source repository, how to build it and its default test settings.
_Avoid_: Engine config, engine family

**Build profile**:
One way of compiling an engine, such as a release or tuning build.
_Avoid_: Build config, variant, preset

**Fork**:
A member's own copy of an Engine's repository, one per member and Engine; their Dev Revisions come from it when it has them.
_Avoid_: Personal repo, mirror

**Read credential**:
The one token an Engine with a private repository is fetched with, by the instance and by workers building it; it is write-only, sent only to the repository's own host, and never shown.
_Avoid_: Secret, deploy key, password

**Archived**:
Of an Engine, retired by its Owners: read-only apart from unarchiving, out of the test form, still shown on its old tests. Engines are archived, never deleted.
_Avoid_: Deleted, disabled

**Revision**:
The exact commit one side of a test plays, given as a branch, tag or commit hash and pinned to one commit when the test is created.
_Avoid_: Branch, version

**Bench**:
The node count an engine's `bench` command searches, which identifies a build of one Revision; a test expects one for each side, typed or read from the commit's `Bench:` line.
_Avoid_: Signature, bench signature

### Testing

**Test**:
Engine-vs-engine games an instance schedules across workers to measure or tune an Engine; one of SPRT, Fixed-games, or SPSA.
_Avoid_: Job, run, tune

**Hash**:
The size in MB of an engine's transposition table for one game. Dev and Base each have their own Hash.

**Fixed-games**:
A test that plays a set number of games and reports the Elo estimate, with no stopping rule.
_Avoid_: Fixed test, match

**SPRT**:
A test that plays games until a sequential probability ratio test accepts or rejects an Elo hypothesis.
_Avoid_: SSPA

**Verdict**:
How an SPRT ended: passed when its log-likelihood ratio crossed the upper bound, failed when it crossed the lower; its results stay as they were at that moment.
_Avoid_: Result, outcome (which mean the games)

**Work**:
What workers are given to play: a Test or a Datagen run. A worker plays one piece of Work at a time.
_Avoid_: Job, task, workload

**Playing**:
Of a worker, connected and holding a live Batch, its newest on that Lane, of Work that hasn't Ended. A connected worker that isn't Playing is Idle; one the instance hasn't heard from lately is Offline, even while it still holds a live Batch.
_Avoid_: Busy, running (which is a state of the work)

**Queued**:
Of a Test or Datagen run, waiting for a worker to take a Batch of it: newly created, or resumed after a pause. Stored as the `pending` state.
_Avoid_: Waiting, pending (in the UI)

**Paused**:
Of a Test or Datagen run, held by someone, or for a Datagen run by the Training data cap, until someone resumes it: its workers stop at their next report, keeping the pairs or Chunks they reported, and it is offered no Batches. Resuming makes it Queued again.
_Avoid_: Suspended, on hold

**Cancelled**:
Of a Test or Datagen run, ended early by someone, or for a Datagen run by a restore that lost its Training data, with no Verdict. Unlike a Verdict it freezes nothing, so reports and Chunks already in flight still count; unlike finishing it by hand, it marks it as stopped short.
_Avoid_: Aborted, killed

**Ended**:
Of a Test or Datagen run, no longer playing: finished (with or without a Verdict) or Cancelled.
_Avoid_: Completed, done

**SPSA**:
A test that tunes an Engine's parameters by playing game pairs between two copies of the same build with opposing parameter perturbations.
_Avoid_: SSPA, tune (as a noun for the run)

**Time control**:
The one search limit both sides of a test play every move to, at Reference NPS: a clock (`[moves/]seconds[+increment]`, such as `10+0.1`), a movetime (`MT=<ms>`), a number of nodes (`N=<nodes>`) or a depth (`D=<depth>`). Clocks and movetimes are played on time; nodes and depth are not.
_Avoid_: TC (in formal text), search limit

**Time forfeit**:
A game an engine lost by running out of time on its clock or movetime. It counts as a normal result, but a worker whose time forfeits pass 5% of at least 50 games on a test played on time is Blocked from it for time losses; a nodes or depth test never Blocks for them.
_Avoid_: Time loss (for one game), flag

**Priority**:
The scheduling level of a Test or Datagen run; a worker is offered only work of the highest priority it can play, and a higher priority waits for running Batches to end rather than interrupting them.
_Avoid_: Urgency

**Throughput**:
The relative weight of a Test or Datagen run within its priority level: the Tests and Datagen runs of one level share their workers' threads in proportion to it, 100 by default.
_Avoid_: Share, weight (in formal text)

**Batch**:
Game pairs from one Test, or Chunks from one Datagen run, leased to one Lane of a worker until a deadline; pairs or Chunks it doesn't finish go back to be played again.
_Avoid_: Job, task, workload

**Lane**:
The set of a worker's game slots, with the CPUs they run on, that plays one Batch at a time: one game's slots for an SPSA Batch, all of the worker's slots for any other.
_Avoid_: Slot group, sub-worker

**Iteration**:
One game pair in an SPSA test; the unit its schedule, run length and history are counted in.
_Avoid_: Step

**Perturbation**:
One set of signs nudging each SPSA parameter up or down, shared by a fixed number of game pairs and applied as one update. It is drawn from the latest parameter values and schedule step when its Lane is about to play it, so only the first of a Batch is drawn at lease.
_Avoid_: Flip set

**Tuned configuration**:
The one Engine, Revision, Bench and per-side settings an SPSA test tunes. It plays both sides, so an SPSA test has no separate Dev and Base configurations.
_Avoid_: Engine config, SPSA side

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

**Book**:
An instance-wide set of opening positions that game pairs start from, identified by its content hash and shared by every engine.
_Avoid_: Opening suite, openings file

**Preset**:
A named set of default test settings on an engine, applied on top of the engine's defaults when creating a test.
_Avoid_: Template, profile

**Override**:
A setting value a test's author chose in place of the default, kept even if it equals the default; a test records which of its settings are overrides.
_Avoid_: Custom setting, change

**Reference NPS**:
The search speed that clocks and movetimes are scaled to, and that estimates how long a nodes Time control takes, so a test plays at the same effective strength on fast and slow workers.
_Avoid_: Scale NPS, base NPS

**NPS factor**:
A test's Reference NPS over a worker's bench speed at full load, measured at the start of each Batch; the worker plays a clock or movetime multiplied by it, and one over the instance's limit makes the worker too slow for that test. A nodes or depth Time control is never scaled, and no factor makes a worker too slow for it.
_Avoid_: Scale factor, speed ratio

**Scale method**:
Whose bench speed gives a test's NPS factor: Base's (the default), Dev's, or the mean of the two factors.
_Avoid_: Scaling mode, scale side

**Saved PGNs**:
The games of a test whose author switched on "Save PGNs", kept as its workers played them: only those of whole game pairs, which download together as one file, even while the test runs.
_Avoid_: Game archive, game logs

**PGN retention**:
The admin's limits on the Saved PGNs an instance keeps: an age after a test ends, and a total size that gives up the oldest ended tests' PGNs first. A test that is still running never loses its PGNs.
_Avoid_: Pruning policy, cleanup

**PGNs deleted**:
Of a test, having lost its Saved PGNs while keeping its results: to PGN retention, or
to a restore from a backup that left them out.
_Avoid_: Pruned, expired

### Datagen

**Datagen run**:
Work that has workers play an Engine's own self-play games with one Network and keep the positions they search as Training data, until a target number of positions is reached. It is scheduled alongside Tests but is not one.
_Avoid_: Datagen test, data job

**Datagen permission**:
What a member needs to create Datagen runs, resume them and raise their targets: an admin grants or revokes it on their account, or includes it in their Invite; approvers and admins always have it. An author who loses it may still wind their runs down: pause, finish or cancel them, or lower their targets.
_Avoid_: Datagen role, trainer

**Training data**:
The positions, with their search scores and game results, that a Datagen run produces, kept on the instance for its author to train the next Network on.
_Avoid_: Dataset, FENs

**Training data deleted**:
Of a Datagen run, having lost its Training data for good while keeping its record: its settings, counts and History. Its author or an approver deletes it, once the run has Ended, or Training data retention does, or a restore from a backup that left it out, which also cancels a run still going.
_Avoid_: Pruned, purged

**Chunk**:
A set number of games of a Datagen run, played by one engine thread from one seed. It counts only once it is complete; an unfinished Chunk is played again from the same seed, which gives the same games.
_Avoid_: Shard, part

**Training data retention**:
The admin's limits on the Training data an instance keeps: an age after a Datagen run ends and a total size, both off unless set, which give up the oldest Ended runs' data first; and a cap on all Training data, always set, that once reached pauses Datagen runs instead of deleting anything, until space is freed or the cap raised and someone resumes them. A Datagen run that is still going never loses its data to them.
_Avoid_: Data quota, cleanup
