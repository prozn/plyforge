# Recorded viriformat

Real Training data for the tests of `plyforge.viriformat`, as an engine's datagen wrote it.
Derive a corrupt case from a recording in the test rather than adding a file for it.

| File | Games | Positions | Datagen seed |
|---|---|---|---|
| `mudskipper-1-game.vf` | 1 | 137 | 1798031378071669010 |
| `mudskipper-3-games.vf` | 3 | 484 | 1798031376268733180 |

Both were recorded on 2026-12-23 on x86-64 Linux from
[mudskipper](https://github.com/prozn/mudskipper) v0.13.9 at commit `e0693a1`, with the
Network `gen1-256` its `network.txt` names. The games, positions and seed are what
mudskipper printed. The [viriformat crate](https://docs.rs/crate/viriformat/3.0.0) 3.0.0,
in a debug build, read the same counts from both and found every move legal.

## Recording another

In a checkout of mudskipper, with Rust, GNU make and curl:

```sh
make EXE=mudskipper-datagen CPU=native FEATURES=datagen
./mudskipper-datagen datagen 1 <games> <new directory>
```

Copy `<new directory>/0.vf` here under the engine's name and its number of games. Use a new
directory each time, since datagen appends to a file that is already there. Add a row above
from the `seed` it prints first and the `games` and `positions` it prints last, note the
commit and Network if they differ, and add the file to `RECORDINGS` in
`server/tests/test_viriformat.py`. Keep it to a few games: one is about 600 bytes.

At `e0693a1` mudskipper seeds itself from the clock, so a recording can't be made again
from its seed. prozn/mudskipper#125 adds `--seed` and an output file.
