# Datagen runs use the engine's own datagen, in deterministic Chunks

A worker playing a Datagen run starts the Engine's own datagen command, one single-threaded process per thread, from a command template on the Engine (`{exe} … {games} {out} {seed}` plus extra arguments). It uploads the viriformat file each process writes. OpenBench's DATAGEN workload works differently ([research](../research/nnue-datagen.md#3-openbench-and-montytest)): the engine only prints openings through `genfens`, fastchess plays fixed-node games from them, and the worker uploads annotated PGN, which someone converts to training data afterwards. About 60 engines support `genfens`, so that route needs no engine changes. We chose the engine's own datagen anyway. Every engine author we looked at already has a datagen command and tunes it themselves: opening verification, adjudication, node limits. Viriformat comes out ready to train on with bullet, at about 4 bytes a position against PGN's tens. And the instance can count positions and check each file itself, without any per-engine output parsing or a conversion step.

Plyforge gives every Chunk its own seed and a fixed number of games, and requires the engine to play the same games for the same seed and build. A Chunk counts only once its whole file arrives. One that isn't finished, because its lease expired or its upload was lost, is played again from the same seed. Data therefore never overlaps or goes missing, and no partial file ever has to be handled. In return, engines must accept a seed, and their datagen search must be node-limited and single-threaded so that it is deterministic.

## Considered Options

- **`genfens` openings, fastchess games and PGN, as OpenBench does**: needs no engine changes, but it is slower and much larger, and needs a PGN-to-training-data conversion that plyforge would have to own or leave to every user. It stays open as a second mode for engines that have only `genfens`.
- **Accept partial output and reissue with a fresh seed**: needs no determinism from the engine, but plyforge would have to trim torn final games and could no longer guarantee that two workers never produce the same games.

## Consequences

- Each engine needs a command template, and most need a small patch to take a seed (mudskipper, Viridithas and Stormphrax all seed from the clock or the OS today). The contract is documented for engine authors.
- Only viriformat is accepted for now. Another format means another checker and position counter on the server.
