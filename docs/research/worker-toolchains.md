# Ways to get compilers onto workers

Research for [prozn/plyforge#7](https://github.com/prozn/plyforge/issues/7). Researched 2026-11-26.

**Question.** Workers build engines from source with `make`. How should we make sure a worker has a suitable toolchain (gcc or clang, make, sometimes rust/cargo)? The options are: detect the system toolchain, ship a Docker image, use zig cc, use conda/pixi, or something else. The answer covers Linux, Windows and macOS, the effect on `-march=native` builds, and what OpenBench and Fishtest do today.

## Answer

**Don't make plyforge own a toolchain. Detect the host's toolchain and report it, and document one supported install route per OS.** Linux gets apt/dnf `build-essential` or our own optional Docker image. Windows gets MSYS2 (UCRT64 or CLANG64). macOS gets the Xcode Command Line Tools. OpenBench and Fishtest both work this way today, and they have converged on the same pieces:

- The worker probes `make` plus `g++` and/or `clang++` at startup, with version checks. For clang it also checks that `llvm-profdata` exists, because PGO builds need it.
- The worker reports the compilers and their versions to the server.
- The server gives a worker only the engines it can build.
- Each project offers an optional Linux Docker image for people who want a ready-made environment.

None of the "bring our own toolchain" options can replace this:

- **zig cc** ships no `make`, no `llvm-profdata` and no clang profile runtime, and it uses only libc++. It can't do the PGO builds engines rely on, and it does nothing for Rust.
- **conda/pixi** give reproducible gcc/clang on Linux and macOS without root. On Windows, though, the conda-forge default is MSVC, which conda-forge can't redistribute, and its MinGW stack is "obsolete and no longer updated". That puts Windows back on MSYS2 or Visual Studio.

**On `-march=native`.** Any approach that runs the compiler on the worker's own CPU keeps native builds working. That covers the system toolchain, MSYS2, the Xcode CLT, and Docker on a Linux host, where containers share the host kernel. Docker Desktop on macOS and Windows runs builds inside a Linux VM. That changes what you are benchmarking (Linux in a VM, not the host OS), and the CPU features the VM exposes decide what "native" means. Treat Docker as Linux-host-only for real workers.

## What the incumbents do

### OpenBench (AndyGrant/OpenBench @ `8b53673`)

- **System toolchain, detected.** At startup, `check_requirements()` requires `make` and picks `g++` if present, else `clang++`. It exits if it finds neither ([Client/worker.py L125-139](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L125-L139)). It gets versions by running each tool with `--version`, `version`, `-v` and `-version` in turn, and regex-matching the output ([L761-770](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L761-L770)).
- **Per-engine compiler requirements come from the server.** Each engine config lists acceptable compilers, optionally with a minimum version (`clang++>=15`). `scan_for_compilers()` takes the first one that runs and is new enough ([L169-197](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L169-L197)). The server then skips public engines the machine has no compiler for, and engines whose OS list excludes the machine ([OpenBench/views.py L786-792](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L786-L792)).
- **The build is just `make`.** The command is `make -j EXE=<name> [CC=|CXX=<compiler>] [EVALFILE=<net>]`. CC/CXX is left off when the chosen "compiler" is `cargo` or `rustc` ([Client/utils.py L179-193](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/utils.py#L179-L193)). Engine authors must support `EXE=` and `CC`/`CXX=`. Non-C engines, such as Rust via cargo, wrap their build in a makefile ([wiki: Requirements For Public Engines](https://github.com/AndyGrant/OpenBench/wiki/Requirements-For-Public-Engines)).
- **The compiler also detects the ISA.** It runs `<cxx> -march=native -dM -E -` and maps the macros to a Stockfish-style ISA name ([Client/isa_detector.py L39-42](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/isa_detector.py#L39-L42)).
- **There is an optional Docker image.** It is `ubuntu:26.04` with `build-essential`, `clang`, `libclang-dev`, and `libclang-rt-dev` "for clang PGO (-fprofile-instr-generate)". It also adds `llvm`, `lld`, the .NET SDK, and a global rustup plus `cargo-pgo` install. It sets `ENV RUSTFLAGS="-C target-cpu=native"` *after* installing cargo-pgo, "so cargo-pgo itself stays portable across worker CPUs" ([Docker/Dockerfile L1-47](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Docker/Dockerfile#L1-L47)). The image only fetches `client.py`; the client bootstraps the rest from the server. A wrapper starts one container per worker, pinned with `--cpuset-cpus`/`--cpuset-mems` ([Docker/manage.py L148-155](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Docker/manage.py#L148-L155), [Docker/README.md](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Docker/README.md)).
- **Windows** is handled by `IS_WINDOWS` branches (for example `fastchess-ob.exe`) ([Client/worker.py L71-72, L437](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L71-L72)). The client doesn't prescribe a toolchain; it only needs `make` and `g++`/`clang++` on `PATH`.

### Fishtest (official-stockfish/fishtest @ `ea59d0c`)

- **System toolchain, detected, with stricter checks.** The minimums are g++ 10.2 and clang++ 11.0 ([worker/worker.py L68-73](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/worker.py#L68-L73)). (The worker doc still says 9.3/10.0 ([docs/6-worker.md L29-30](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/docs/6-worker.md)), so the code is the source of truth.) Versions come from parsing `g++ -E -dM -` macros. The worker rejects "clang++ poses as g++", which is Apple's `g++` shim. It rejects clang if `llvm-profdata` is missing, and runs it through `xcrun` on macOS ([worker.py L1007-1120](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/worker.py#L1007-L1120)). It also requires `make` and `strip` ([L1122-1149](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/worker.py#L1122-L1149)). The user picks the compiler with `--compiler {g++,clang++}`, and g++ is the default ([L612-625, L752-757](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/worker.py#L612-L625)).
- **Build.** The command is `make -j profile-build ARCH=<arch> COMP=<gcc|mingw|clang>`. `COMP=mingw` is used for g++ on Windows. Apple Silicon uses plain `build` instead of `profile-build` ([worker/games.py L905-919](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L905-L919)). `ARCH=native` is used whenever the Stockfish Makefile has a `native` target ([games.py L730-737](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L730-L737)).
- **Windows means MSYS2.** The wiki's supported routes all install MSYS2: via winget, via Chocolatey, or by hand. Users are told to update it monthly with `pacman -Syuu` ([wiki: Running the worker on Windows](https://github.com/official-stockfish/fishtest/wiki/Running-the-worker-on-Windows)). CI tests the worker under MSYS2 `mingw64`, `ucrt64`, `clang64` and `clangarm64`, installing only `make`, python and the env's gcc or clang ([.github/workflows/worker_msys2.yaml](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/.github/workflows/worker_msys2.yaml)).
- **macOS means the Xcode Command Line Tools,** which provide clang ([wiki: Running the worker on macOS](https://github.com/official-stockfish/fishtest/wiki/Running-the-worker-on-macOS)).
- **Linux means `apt install build-essential`** ([wiki: Running the worker on Linux](https://github.com/official-stockfish/fishtest/wiki/Running-the-worker-on-Linux)).
- **There is an optional Docker image** (`alpine:edge` with gcc, g++, clang, llvm, make, musl-dev). The wiki pitches it as a way "to get the latest compilers and tools" ([docker-fishtest/worker/Dockerfile @ `4d5512b`](https://github.com/official-stockfish/docker-fishtest/blob/4d5512bb378200c400fad22d3d32cd7f875a0de1/worker/Dockerfile), [wiki: Run the worker using Docker](https://github.com/official-stockfish/fishtest/wiki/Run-the-worker-using-Docker)).

## The options

### 1. System toolchain plus detection (what both incumbents do)

- **Linux:** a distro package such as `build-essential` gives gcc, g++ and make ([Fishtest Linux wiki](https://github.com/official-stockfish/fishtest/wiki/Running-the-worker-on-Linux)). Rust comes from rustup.
- **macOS:** Apple's Command Line Tools package "contains the same macOS SDK, man (manual) pages, and toolchain binaries that ship with Xcode". It installs with `xcode-select --install` into `/Library/Developer/CommandLineTools`, and "you can only install one version of the package on your Mac at a time" ([Apple: Installing the command-line tools](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools)). Apple's `g++` is clang, which Fishtest explicitly detects. Apple's `llvm-profdata` is reached through `xcrun` ([fishtest worker.py L1019-1020, L1099](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/worker.py#L1019-L1020)).
- **Windows:** MSYS2. Its current environments are UCRT64 (gcc, libstdc++), CLANG64 (llvm, libc++, lld) and CLANGARM64 (aarch64). MSYS2 says "if you are unsure, go with UCRT64"; MINGW64 (msvcrt) is now listed as legacy ([MSYS2: Environments](https://www.msys2.org/docs/environments/)). Install can be headless: `msys2-x86_64-latest.exe in --confirm-command --accept-messages --root C:/msys64`, or by extracting the `.sfx.exe` base archive ([MSYS2: Installer](https://www.msys2.org/docs/installer/)). MSYS2 needs 64-bit Windows 10+ ([MSYS2: Windows support](https://www.msys2.org/docs/windows_support/)). `make` and Rust are packaged for ucrt64, clang64 and clangarm64 ([packages: make](https://packages.msys2.org/base/make), [packages: mingw-w64-rust](https://packages.msys2.org/base/mingw-w64-rust)). Rust note: rustup's default on Windows is the MSVC ABI, which "requires an installation of Visual Studio". The GNU ABI toolchain (`x86_64-pc-windows-gnu`) pairs with MinGW/MSYS2 ([rustup book: Windows](https://rust-lang.github.io/rustup/installation/windows.html)).
- **`-march=native`:** works with no caveats. GCC defines `native` as "determining the processor type of the compiling machine" ([GCC x86 options](https://gcc.gnu.org/onlinedocs/gcc/x86-Options.html)), and here the compiling machine is the worker.
- **Cost:** compiler versions differ between workers, so the worker must report them (both incumbents send them to the server) and the server must filter on minimum versions. Users install things themselves, and the plyforge docs carry that burden.

### 2. Plyforge-provided Docker image

- **Linux hosts:** this is the strongest "just works" option, and both incumbents ship one (see above). A container "shares [the host] machine's kernel" instead of booting its own like a VM ([Docker: What is a container](https://docs.docker.com/get-started/docker-concepts/the-basics/what-is-a-container/)). The compiler therefore runs directly on the worker's CPU, and `-march=native` / `target-cpu=native` behave as on the host. OpenBench relies on this when it sets `RUSTFLAGS="-C target-cpu=native"` in its image. Cores can be pinned with `--cpuset-cpus` ([Docker: Resource constraints](https://docs.docker.com/engine/containers/resource_constraints/)).
- **One image-building pitfall:** anything compiled *into* the image (for example cargo tools) must not use native flags, or the image breaks on other CPUs. OpenBench orders its Dockerfile around exactly this ([Dockerfile L44-47](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Docker/Dockerfile#L44-L47)).
- **macOS/Windows hosts:** Docker Desktop runs Linux containers on a VM backend. On Windows that is WSL 2, Hyper-V or Docker VMM; on Windows, "Windows containers" are a separate mode ([Docker Desktop: Windows install](https://docs.docker.com/desktop/setup/install/windows-install/)). On Apple silicon it uses a VM manager ([Docker Desktop: Mac install](https://docs.docker.com/desktop/setup/install/mac-install/)). *Inference:* such a worker benchmarks Linux inside a VM, not the host OS, and "native" means whatever CPU features the hypervisor passes through. Docker Desktop also needs a paid subscription for commercial use in organisations with more than 250 employees or more than $10M revenue ([Docker Desktop: Mac install](https://docs.docker.com/desktop/setup/install/mac-install/)). The image should be advertised as a Linux-host convenience, not the cross-platform answer.
- **Glibc vs musl:** Fishtest's image is Alpine (musl), and OpenBench's is Ubuntu (glibc). Either works for engines. glibc is the safer default for Rust crates and `libclang`-based bindgen, which is why OpenBench installs `libclang-dev` ([Dockerfile L6-13](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Docker/Dockerfile#L6-L13)).

### 3. zig cc

- Zig is "also a C compiler" and "ships with libc", and "advanced CPU features are enabled by default, unless cross-compiling". Its own `--verbose-cc` output shows it passing `-march=native` ([Zig overview](https://ziglang.org/learn/overview/)). So native builds are the default.
- **Blockers for us**, from inspecting the contents of the official 0.17.1 Linux tarball ([download index](https://ziglang.org/download/index.json)): it holds one `zig` binary plus `lib/` sources, including libc++/libc++abi/libunwind. There is no `make`, no `llvm-profdata`, no compiled clang profile runtime (`libclang_rt.profile`), and no libstdc++. *Inference:* engine `profile-build` targets don't work with it. Fishtest refuses clang without `llvm-profdata`, and OpenBench's image installs `libclang-rt-dev` specifically for PGO. Engines that assume g++/libstdc++ behaviour may also differ. Zig also does nothing for Rust/cargo engines.
- **Verdict:** not a primary toolchain. It is at most a curiosity for C-only engines.

### 4. conda-forge (conda/mamba) or pixi

- conda-forge ships its own compilers. `conda install compilers` (or `c-compiler`/`cxx-compiler`) installs them for direct use with activation scripts, and `rust` is also a compiler package. The defaults are "GCC on Linux, Clang on macOS and VS2022 on Windows" ([conda-forge: Compilers and Runtimes](https://conda-forge.org/docs/maintainer/infrastructure/)). `make` is packaged too ([conda-forge/make](https://anaconda.org/conda-forge/make)).
- **Windows gap:** "conda-forge is not allowed to redistribute the MSVC compiler … users … have to install Microsoft Visual Studio manually". Engine makefiles expect a GCC-like `make` + `g++`, not MSVC. The MinGW alternative (`m2w64_*`) is "obsolete and no longer updated" ([same page](https://conda-forge.org/docs/maintainer/infrastructure/)).
- pixi is a conda-ecosystem package manager with "lock files built-in" that "works on Linux, macOS, Windows" ([pixi.sh](https://pixi.sh/latest/)). It would let a worker pin an exact gcc/clang per platform without root.
- **`-march=native`:** works, because the compiler runs on the host.
- **Verdict:** a reasonable *optional* path for unprivileged Linux/macOS users, or if we ever want pinned compiler versions fleet-wide. It doesn't solve Windows and adds a heavyweight dependency, so it shouldn't be the default.

### 5. Other notes

- **Visual Studio / MSVC:** engine makefiles target GCC-style drivers (`CXX=`, `COMP=mingw`/`gcc`/`clang`) in both incumbents. MSVC is only relevant as the Rust MSVC-ABI linker ([rustup book](https://rust-lang.github.io/rustup/installation/windows.html)).
- **Compiler variance between workers** *(inference)*: each test's base and dev binaries are built on the same worker with the same compiler. Compiler differences between workers therefore change speed (nps), not the paired comparison. That is why "detect and report" is acceptable rather than "pin everywhere". Reporting the compiler and version per worker (both incumbents do) keeps it auditable.

## Recommendation for plyforge

1. **Worker:** probe `make`, `g++`, `clang++` (with `llvm-profdata`, via `xcrun` on macOS), `cargo`/`rustc`, and versions. Report them with the worker's capabilities, and let the server match engines to workers on compiler and minimum version, as OpenBench does. Copy Fishtest's guards (Apple `g++`-is-clang detection, `llvm-profdata` check).
2. **Docs/install routes:** Linux: distro packages + rustup. Windows: MSYS2 UCRT64 (gcc) or CLANG64, plus `make`, with GNU-ABI Rust. macOS: Xcode CLT + rustup.
3. **Ship an optional Linux Docker image** with gcc, clang, llvm/`libclang-rt` for PGO, make and rustup, built without native flags baked into image contents. Document it for Linux hosts only.
4. **Don't adopt** zig cc or conda/pixi as the default. Revisit pixi only if fleet-wide compiler pinning becomes a requirement.

## Sources

- OpenBench source @ [`8b53673`](https://github.com/AndyGrant/OpenBench/tree/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c) and [wiki](https://github.com/AndyGrant/OpenBench/wiki)
- Fishtest source @ [`ea59d0c`](https://github.com/official-stockfish/fishtest/tree/ea59d0c793613882480198bf5402401054046ad7), [wiki](https://github.com/official-stockfish/fishtest/wiki), [docker-fishtest @ `4d5512b`](https://github.com/official-stockfish/docker-fishtest/tree/4d5512bb378200c400fad22d3d32cd7f875a0de1)
- [MSYS2 docs](https://www.msys2.org/docs/) (environments, installer, windows_support)
- [Apple: Installing the command-line tools](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools)
- [Docker docs](https://docs.docker.com/) (what is a container, resource constraints, Desktop Mac/Windows install)
- [Zig overview](https://ziglang.org/learn/overview/), [Zig 0.17.1 download](https://ziglang.org/download/)
- [conda-forge infrastructure: compilers](https://conda-forge.org/docs/maintainer/infrastructure/), [pixi](https://pixi.sh/latest/)
- [rustup book: Windows](https://rust-lang.github.io/rustup/installation/windows.html)
- [GCC x86 options](https://gcc.gnu.org/onlinedocs/gcc/x86-Options.html)
