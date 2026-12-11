# Libraries for Book intake hardening

Research for [#122](https://github.com/prozn/plyforge/issues/122). Researched 2026-12-11.

The question: for each guard that `server/src/plyforge/books.py` writes by hand on branch `issue-122`, would a maintained library do it as well or better?

**Sources** (primary only: source read at the release tag and checked against the PyPI sdist, PyPI release metadata, and the projects' own docs. Crafted inputs were run in a scratch environment on CPython 3.14.4.)

- stream-unzip [`v0.0.101`](https://github.com/uktrade/stream-unzip/releases/tag/v0.0.101) (commit `b61dcf1`, PyPI 2026-03-03, MIT). Below, `SU:` is `https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/`. Its dependency stream-inflate is [`v0.0.43`](https://github.com/michalc/stream-inflate/tree/813d4555a6bd620a9342ec7e17a6a01a5e58441e) (PyPI 2026-03-04, MIT).
- python-libarchive-c [`5.3`](https://github.com/Changaco/python-libarchive-c/tree/7e8cb8556e45d4b22ba7b0726fb640ef6253cfcc) (PyPI 2025-05-22, CC0; last commit 2026-10-26). `LAC:` is `https://github.com/Changaco/python-libarchive-c/blob/7e8cb8556e45d4b22ba7b0726fb640ef6253cfcc/`. libarchive [`v3.8.11`](https://github.com/libarchive/libarchive/tree/03036ffa409a2aa1c5bbad35be2202641a040fda); `LA:` is `https://github.com/libarchive/libarchive/blob/03036ffa409a2aa1c5bbad35be2202641a040fda/`. CVEs come from the [NVD CVE API 2.0](https://services.nvd.nist.gov/rest/json/cves/2.0) (keyword `libarchive`, published 2024-01-01 to 2026-12-11) and [libarchive's GitHub advisories](https://github.com/libarchive/libarchive/security/advisories).
- python-zstandard [`0.26.0`](https://github.com/indygreg/python-zstandard/tree/bcb8355ec313b7c2653a9eb033572d27e33c06a3) (PyPI 2026-12-04, BSD-3-Clause); `ZS:` is `https://github.com/indygreg/python-zstandard/blob/bcb8355ec313b7c2653a9eb033572d27e33c06a3/`. pyzstd [`0.20.1`](https://github.com/Rogdham/pyzstd/tree/20aabfc4d6fa43ce44048149d721be583e89984f) (PyPI 2026-11-29, BSD-3-Clause); `PZ:` is `https://github.com/Rogdham/pyzstd/blob/20aabfc4d6fa43ce44048149d721be583e89984f/`. zstd [`v1.5.7` `lib/zstd.h`](https://github.com/facebook/zstd/blob/v1.5.7/lib/zstd.h).
- python-chess [`v2.0.0`](https://github.com/niklasf/python-chess/tree/0ae24c0791c05276a67fa1f54b8170f051168ce3) (PyPI `chess` 2026-12-06, GPL-3.0-or-later); `PC:` is `https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/`.
- CPython [`v3.14.11`](https://github.com/python/cpython/tree/28de0e370c679378fe11ef1de8aecc6df1329e99); `CP:` is `https://github.com/python/cpython/blob/28de0e370c679378fe11ef1de8aecc6df1329e99/`.
- Reference figures: [bzip2 manual §2.5](https://sourceware.org/bzip2/manual/manual.html) and [zlib technical details](https://zlib.net/zlib_tech.html).

## Answer in brief

Keep nearly all of plyforge's own code. No library on this list replaces a guard and also drops a dependency or a risk.

- **Lines and control bytes:** no library does this. python-chess reads lines with no length bound at all.
- **ZIP:** stream-unzip is the only real alternative, and it is better at one thing. It never reads the central directory, so `_ArchiveFile` would go. That class depends on how CPython's zipfile reads, which is fragile. Against that, stream-unzip can't be told which compression methods to allow, it refuses some valid stored ZIPs, and it would make plyforge decompress every entry in the archive, not just the Book. It also brings pycryptodome, a compiled Rust extension and stream-inflate. libarchive-c is a poor fit.
- **Zstandard:** stdlib `compression.zstd` is already the best choice. pyzstd now wraps it. python-zstandard adds only a dependency and a trap: its streaming reader stops after the first frame by default.
- **PGN and EPD:** keep the regex form check for intake. It is about 9× faster than python-chess, and python-chess is lenient in ways intake must not be. python-chess is the right tool if plyforge later wants legality checks, as an extra pass on top of the form check, once its GPL licence has been checked.

## 1. Line length and control bytes

Our code refuses a line over 1 MB before it holds the line in full, and refuses ASCII control bytes other than tab, CR and LF ([`books.py` L62-69, L415-446](../../server/src/plyforge/books.py#L62-L69)).

None of the libraries does either. The one that reads text, python-chess, calls `handle.readline()` with no size argument ([PC:chess/pgn.py L2065](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/pgn.py#L2065) and the later calls in `read_game`). It also joins a multi-line `{` comment into one string until it finds a `}` ([L2191-2203](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/pgn.py#L2191-L2203)). Measured with a visitor that builds no game tree:

- a 50 MB single-line comment peaked at **200 MB** of traced memory;
- an unterminated comment followed by 50 MB of short lines peaked at **128 MB**.

So if python-chess is ever used, it has to run behind our line bound and the cap, never in place of them. **Keep our code.**

## 2. ZIP

Our code does four things ([`books.py` L52-61, L308-349](../../server/src/plyforge/books.py#L52-L61)):

- it allows only stored or Deflate members;
- it refuses encrypted members;
- `_ArchiveFile` refuses any single read over 1 MB while `zipfile.ZipFile` opens the archive;
- it refuses an archive that lists more than 64 entries.

The `_ArchiveFile` guard exists because zipfile reads the whole central directory in one `fp.read(size_cd)` ([CP:Lib/zipfile/\_\_init\_\_.py L1586-1587](https://github.com/python/cpython/blob/28de0e370c679378fe11ef1de8aecc6df1329e99/Lib/zipfile/__init__.py#L1586-L1587)).

The method allowlist matters more on 3.14 than it used to. zipfile now decodes method 93 (Zstandard) with a bare `zstd.ZstdDecompressor()`, with no window option ([L882-893](https://github.com/python/cpython/blob/28de0e370c679378fe11ef1de8aecc6df1329e99/Lib/zipfile/__init__.py#L882-L893)). libzstd's default limit is then a 2^27 = 128 MB window ([zstd.h L1287-1288](https://github.com/facebook/zstd/blob/v1.5.7/lib/zstd.h#L1287-L1288)). Our allowlist is what keeps a Zstandard-in-ZIP upload under the 8 MB window we set for bare `.zst` files.

zipfile has its own defence against overlapping-entry bombs: it raises `BadZipFile("Overlapped entries … (possible zip bomb)")` and only warns in one edge case ([L1805-1817](https://github.com/python/cpython/blob/28de0e370c679378fe11ef1de8aecc6df1329e99/Lib/zipfile/__init__.py#L1805-L1817)). Its docs say nothing more than that bombs can exhaust resources ([CP:Doc/library/zipfile.rst L1045-1052](https://github.com/python/cpython/blob/28de0e370c679378fe11ef1de8aecc6df1329e99/Doc/library/zipfile.rst#L1045-L1052)).

### stream-unzip

**How it reads.** It reads local headers in order and stops at the first central-directory or end-of-central-directory signature. It drains the rest of the archive without parsing it ([SU:python/stream_unzip/\_\_init\_\_.py L476-488](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L476-L488)). The central directory is never read, so nothing like `_ArchiveFile` is needed. On the other hand, it trusts local headers alone. Its docs tell callers to treat names and sizes as untrusted ([SU:docs/get-started.md L46](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/docs/get-started.md#L46)). Inference: for plyforge, a local header that disagrees with the central directory doesn't matter. We store the decompressed text, not the archive, so whatever stream-unzip yields is what gets checked and stored.

**Methods.** It accepts methods 0, 8, 9 and 12 (stored, Deflate, Deflate64 and bzip2) and raises `UnsupportedCompressionTypeError` for any other ([L428-429](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L428-L429)). It has **no parameter to narrow that list**. Each member comes back as only `(name, size, chunks)` ([L474](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L474)), so the caller can't even see the method. In a test, a `ZIP_BZIP2` member was accepted and an LZMA one refused. The two extra methods are cheap on memory:

- bzip2 decompression needs at most about 3.7 MB ([bzip2 manual §2.5](https://sourceware.org/bzip2/manual/manual.html));
- Deflate64 runs in stream-inflate, which ships compiled wheels. Inference from the format: its window is 64 KB.

Our "LZMA can allocate far more memory" worry doesn't apply, because stream-unzip refuses LZMA.

**Encryption.** With `password=None`, a ZipCrypto or AES member raises `MissingZipCryptoPasswordError` or `MissingAESPasswordError` before any decryption ([L392-396](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L392-L396)). `allowed_encryption_mechanisms` can narrow things further ([L37](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L37), [L398-422](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L398-L422)). Strong encryption, patched data and masked headers raise `UnsupportedFlagsError` ([L376-382](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L376-L382)). It refuses encryption as well as our check does, and it reads the flag from the local header that it actually decodes.

**Bombs and memory.** It has no size or ratio limits. Deflate output is produced lazily, in pieces of at most `chunk_size` (64 KB by default) ([L30](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L30), [L139-143](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L139-L143)). A 200 KB archive holding 200 MB of zeros peaked at 0.5 MB when we stopped after 50 MB, so our `CappedWriter` would still do the bounding.

Every member has to be read to the end, or the next step raises `UnfinishedIterationError` ([L490-493](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L490-L493)). That brings a new cost (inference). To enforce "one file, skipping folders and `__MACOSX/`", plyforge would have to decompress every other member too. Deflate expands up to 1032:1 ([zlib tech](https://zlib.net/zlib_tech.html)), so a 1 MB `__MACOSX` member could cost about 1 GB of inflation unless we cap the bytes drained. Today zipfile never touches the other members. An archive of 200,000 one-byte entries took 1.3 s to walk with constant memory, so an entry cap would still be wanted for CPU, though not for memory.

**Data descriptors.** A stored member with a data descriptor and a zero size in its local header raises `NotStreamUnzippable` ([L449-455](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L449-L455); [SU:docs/limitations.md L12-14](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/docs/limitations.md#L12-L14)). CPython's own zipfile makes exactly that when it writes a stored member to a stream it can't seek; we reproduced it. zipfile reads those archives fine today. Deflated members with data descriptors work, because stream-unzip matches the descriptor against the CRC and sizes it has computed ([L314-370](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L314-L370)).

**Errors.** Errors form one hierarchy under `UnzipError`, and the data errors are also `ValueError`s ([L556-686](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L556-L686)). That maps cleanly onto `BookError`.

**Python 3.14 and maintenance.**

- cp314 wheels are on PyPI, and CI runs 3.14.0 ([SU:.github/workflows/test.yml L24-31](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/.github/workflows/test.yml#L24-L31)). It imported and ran on 3.14.4 in our test.
- There have been 101 releases, all still `0.0.x`. Recent commits are dependabot bumps to the docs site.
- `import stream_unzip` loads pycryptodome and a Rust `_zipcrypto` extension whether or not anything is encrypted ([L8-15](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/python/stream_unzip/__init__.py#L8-L15); [SU:pyproject.toml](https://github.com/uktrade/stream-unzip/blob/b61dcf1ee4ea581c940a9950b33d8af335177082/pyproject.toml)).
- No security advisories are published for it.

### libarchive-c

- **Allowlists.** `new_archive_read` takes one format name and one filter name ([LAC:libarchive/read.py L48-66](https://github.com/Changaco/python-libarchive-c/blob/7e8cb8556e45d4b22ba7b0726fb640ef6253cfcc/libarchive/read.py#L48-L66)). That means `format_name="zip"` with filter `none`, or `raw` with filter `gzip`: one reader per container, much as we do now.
- **No ZIP method allowlist.** libarchive's ZIP reader decodes stored, Deflate, bzip2, LZMA, XZ, Zstandard and PPMd ([LA:libarchive/archive_read_support_format_zip.c L3576-3606](https://github.com/libarchive/libarchive/blob/03036ffa409a2aa1c5bbad35be2202641a040fda/libarchive/archive_read_support_format_zip.c#L3576-L3606)), and its documented ZIP read options don't restrict this ([LA:libarchive/archive_read_set_options.3 L256-270](https://github.com/libarchive/libarchive/blob/03036ffa409a2aa1c5bbad35be2202641a040fda/libarchive/archive_read_set_options.3#L256-L270)). The binding has no `read_set_options` call in any case; only the write side has one ([LAC:libarchive/ffi.py L304](https://github.com/Changaco/python-libarchive-c/blob/7e8cb8556e45d4b22ba7b0726fb640ef6253cfcc/libarchive/ffi.py#L304)).
- **No memory limit.** The zstd filter creates a plain `ZSTD_DStream` and never sets a window parameter ([LA:libarchive/archive_read_support_filter_zstd.c L242](https://github.com/libarchive/libarchive/blob/03036ffa409a2aa1c5bbad35be2202641a040fda/libarchive/archive_read_support_filter_zstd.c#L242)). Inference from that: libzstd's 128 MB default applies.
- **System library.** It loads whatever `find_library('archive')` finds, or `$LIBARCHIVE` ([LAC:libarchive/ffi.py L25-26](https://github.com/Changaco/python-libarchive-c/blob/7e8cb8556e45d4b22ba7b0726fb640ef6253cfcc/libarchive/ffi.py#L25-L26)). The safety of intake would then depend on the Docker image's libarchive version.
- **Security record.** NVD lists about 22 CVEs in libarchive itself from 2024 to 2026, plus about ten in Microsoft's Windows build. Most are in RAR/RAR5, tar, zisofs and WARC, which a `zip`-only reader wouldn't load. One is in the ZIP reader: [CVE-2024-37407](https://nvd.nist.gov/vuln/detail/CVE-2024-37407), an out-of-bounds read when `mac-ext` is enabled. libarchive's own advisories add [CVE-2025-5915](https://github.com/libarchive/libarchive/security/advisories) and the 2026 ZIP-writer [CVE-2026-45308](https://github.com/libarchive/libarchive/security/advisories).

It is a C parser for hostile input with no ZIP method allowlist. **Don't use it.**

### Other libraries

I found no maintained "safe zip" library with primary documentation that beats the above. The nearest built-in defence is zipfile's overlap check, cited above.

## 3. Zstandard

Our code opens frames with `compression.zstd` and `DecompressionParameter.window_log_max = 23`, and recognises a leading skippable frame by its magic ([`books.py` L44-51, L289-305](../../server/src/plyforge/books.py#L44-L51)).

**Stdlib behaviour.**

- `window_log_max` is documented as the way to limit decompression memory ([CP:Doc/library/compression.zstd.rst L753-759](https://github.com/python/cpython/blob/28de0e370c679378fe11ef1de8aecc6df1329e99/Doc/library/compression.zstd.rst#L753-L759)).
- `ZstdFile` reads across frames, and builds a fresh decompressor *with the same options* for each new frame ([CP:Lib/compression/\_common/\_streams.py L86-95](https://github.com/python/cpython/blob/28de0e370c679378fe11ef1de8aecc6df1329e99/Lib/compression/_common/_streams.py#L86-L95)). So the 8 MB cap holds for every frame of a pzstd file, not just the first.
- libzstd passes over skippable frames itself; their magic covers 0x184D2A50 to 0x184D2A5F ([zstd.h L144](https://github.com/facebook/zstd/blob/v1.5.7/lib/zstd.h#L144)). Our `_is_skippable_frame` is only there to tell the container apart. Any library would need that sniffing.

**python-zstandard.** `ZstdDecompressor(max_window_size=…)` takes kibibytes ([ZS:zstandard/backend_cffi.py L3690-3693](https://github.com/indygreg/python-zstandard/blob/bcb8355ec313b7c2653a9eb033572d27e33c06a3/zstandard/backend_cffi.py#L3690-L3693)), which is the same control as ours. Its `stream_reader` defaults to `read_across_frames=False` and "decompression is stopped at frame boundaries" ([L3877-3882, L3901-3903](https://github.com/indygreg/python-zstandard/blob/bcb8355ec313b7c2653a9eb033572d27e33c06a3/zstandard/backend_cffi.py#L3877-L3882)). With the default, a multi-frame pzstd Book would be silently cut short. It adds nothing plyforge needs.

**pyzstd.** Since 0.19.0 it is a wrapper over the stdlib module: "completely refactored to use the Zstandard implementation from the standard library" ([PZ:CHANGELOG.md L20-25](https://github.com/Rogdham/pyzstd/blob/20aabfc4d6fa43ce44048149d721be583e89984f/CHANGELOG.md#L20-L25)). It imports `compression.zstd` on 3.14 ([PZ:src/pyzstd/\_\_init\_\_.py L17-20](https://github.com/Rogdham/pyzstd/blob/20aabfc4d6fa43ce44048149d721be583e89984f/src/pyzstd/__init__.py#L17-L20)), and its `windowLogMax` is the stdlib parameter ([L128](https://github.com/Rogdham/pyzstd/blob/20aabfc4d6fa43ce44048149d721be583e89984f/src/pyzstd/__init__.py#L128)). Nothing to gain.

**Keep our code.**

## 4. PGN and EPD checks

Our code checks form with regexes: tag pairs, SAN shapes, brackets, a result ending each game, and the four leading FEN fields with eight ranks of eight squares and one king each ([`books.py` L125-275](../../server/src/plyforge/books.py#L125-L275)).

### How python-chess handles errors

- The base `BaseVisitor.handle_error` raises ([PC:chess/pgn.py L1609-1611](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/pgn.py#L1609-L1611)).
- The default `GameBuilder.handle_error` logs, appends to `game.errors` and carries on ([L1711-1742](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/pgn.py#L1711-L1742)).
- On an illegal or ambiguous SAN, `read_game` reports it and skips the rest of that variation ([L2245-2251](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/pgn.py#L2245-L2251)).
- Its docs call the parser "relatively forgiving": it "skips over tokens it can not parse" ([L2049-2052](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/pgn.py#L2049-L2052)). A token that doesn't match `_MOVETEXT_REGEX` never reaches `handle_error` at all ([L90-111](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/pgn.py#L90-L111)).

### What it let through in tests

Even with a raising visitor:

| Input | python-chess (raising visitor) | Our form check |
| --- | --- | --- |
| `1. e4 zz9 e5 *` | no error | refused |
| `1. e4 e5` with no result | no error | refused |
| `1. e4 e5 2. Ke3 *` | `IllegalMoveError` | passes (it checks form, not legality) |

`chess.Board(fen)` raises only on FEN *syntax*. It accepted an empty board with no kings. Legality needs `Board.is_valid()` / `status()` ([PC:chess/\_\_init\_\_.py L2985-2990](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/__init__.py#L2985-L2990), [L4234-4240](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/__init__.py#L4234-L4240)).

Games also end differently. python-chess ends a game at a blank line ([L2042-2043](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/pgn.py#L2042-L2043), [L2176-2178](https://github.com/niklasf/python-chess/blob/0ae24c0791c05276a67fa1f54b8170f051168ce3/chess/pgn.py#L2176-L2178)); we end one at its result. Inference: the two can count games differently on unusual files.

### CPU cost

On 20,000 random 16-ply games (3.5 MB), on CPython 3.14:

| Reader | Time | Per game |
| --- | --- | --- |
| `take_in` (decompress, check, hash and stage) | 0.45 s | 0.02 ms |
| `read_game` with a raising, tree-free visitor | 3.6 s | 0.18 ms |
| `read_game` with `GameBuilder` | 4.2 s | 0.21 ms |

Inference by linear extrapolation: a Book at the default 512 MB cap would take about 9 minutes to check with python-chess, against about 1 minute for intake today.

### Licence

python-chess is GPL-3.0-or-later (PyPI metadata). The plyforge repo declares no licence. Inference: depending on python-chess may limit how plyforge can be licensed or distributed, so the owner should decide that before adopting it.

### Recommendation

Keep the form check for intake. python-chess is the right tool for **legality** checks later, under three conditions:

- run it as an extra pass after the form check and inside the existing line bound and cap;
- use a `BaseVisitor` subclass that keeps `handle_error` raising and builds no tree;
- call `Board.is_valid()` on every FEN.

Its tolerance for unknown tokens means it can't replace the form check, only add to it.

## Summary

| Concern | Our code today | Best library option | Recommendation | Why |
| --- | --- | --- | --- | --- |
| Lines over 1 MB; control bytes | `_Lines`, `_CONTROL` | none | Keep our code | No library bounds lines; python-chess's `readline()` and comment joining are unbounded (200 MB peak on a 50 MB line). |
| ZIP methods | allowlist of stored and Deflate | stream-unzip (fixed set: stored, Deflate, Deflate64, bzip2) | Keep our code | stream-unzip can't narrow its set or report the method. libarchive-c decodes LZMA, XZ, Zstd and PPMd. Our list also blocks Zstd-in-ZIP, which 3.14's zipfile decodes with a 128 MB window. |
| ZIP encryption | refuse flag bit 0 | stream-unzip (refuses without a password) | Keep our code | stream-unzip is equal, not better, and costs pycryptodome and a Rust extension. |
| ZIP central directory and entry count | `_ArchiveFile` 1 MB read bound; 64 entries | stream-unzip (never reads the central directory) | Keep for now; stream-unzip is the fallback | stream-unzip removes reliance on zipfile's internal `fp.read(size_cd)`, but refuses stored members with data descriptors and makes us decompress every member. The memory test in `test_book_intake.py` will catch a zipfile change. |
| Zstandard window and frames | stdlib `window_log_max=23`; skippable-frame sniffing | stdlib `compression.zstd` | Keep our code | It caps every frame. pyzstd wraps it. python-zstandard stops after one frame by default. Sniffing is needed whatever library is used. |
| PGN and EPD form | own regexes | python-chess 2.0.0 | Keep; maybe add python-chess later for legality | About 9× slower, silently skips unknown tokens, accepts a missing result and kingless FENs without `is_valid()`, and is GPL-3.0-or-later. |
