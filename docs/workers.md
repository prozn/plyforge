# Running a worker

A worker builds the two revisions of a test, plays its games through fastchess and
reports the results to the instance. It also plays Datagen runs with an engine's own
[datagen command](#the-datagen-command). Team members run workers on their own machines.

Create a worker token on the instance's Worker tokens page, then start the worker:

```sh
uvx plyforge-worker --url https://plyforge.example --token plfw_…
```

The first run saves the URL, the token and a new worker ID, so later runs need no
arguments. To build engines the worker needs git, `make` and a C/C++ compiler.
`plyforge-worker --help` lists every option. Each option also has a matching
`PLYFORGE_*` environment variable.

The worker keeps its config, caches and pending uploads in its home directory,
`~/.plyforge-worker`. `--home` or `PLYFORGE_WORKER_HOME` puts it elsewhere. Each
Batch is played in a directory under `games/` there, so the worker writes nothing where
it was started. The directory goes when the Batch ends, and the worker clears
any that it left when killed mid-Batch as it next starts.

## Installing

The worker is a Python program that [uv](https://docs.astral.sh/uv/) installs and runs:
`uvx` fetches it, and the Python it needs, on first use. The worker doesn't install
compilers. It finds the ones on the `PATH` at startup, logs them and tells the instance,
which gives it only the Engines it can build. An Engine built with gcc or clang needs
`make` and that compiler. A Rust engine needs `make` and Rust, from rustup. clang's
profile-guided builds also need `llvm-profdata`.

Each operating system has one supported route.

### Linux

Install uv (`curl -LsSf https://astral.sh/uv/install.sh | sh`), then the build tools
from the distribution's packages:

```sh
sudo apt install build-essential git clang llvm        # Debian, Ubuntu
sudo dnf install gcc gcc-c++ make git clang llvm       # Fedora
sudo pacman -S --needed base-devel git clang llvm      # Arch
```

`clang` and `llvm` (for `llvm-profdata`) are needed only for Engines built with clang.
For Rust engines, install Rust with [rustup](https://rustup.rs). Engines that pin a
version in `rust-toolchain.toml` get it from rustup on their first build.

The [Docker image](#docker-image) is a ready-made alternative on Linux.

### Windows

Install uv (`winget install astral-sh.uv`), Git for Windows (`winget install Git.Git`) and
[MSYS2](https://www.msys2.org) (`winget install MSYS2.MSYS2`). Then, in the MSYS2
**UCRT64** shell, install `make`, gcc, clang with `llvm-profdata`, and Rust:

```sh
pacman -S make mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-clang \
    mingw-w64-ucrt-x86_64-llvm-tools mingw-w64-ucrt-x86_64-rust
```

MSYS2's Rust uses the GNU ABI, which links with MSYS2's gcc. rustup's default for
Windows uses the MSVC ABI and needs Visual Studio. If you prefer rustup, install it with
the `stable-x86_64-pc-windows-gnu` toolchain. Use CLANG64 instead of UCRT64
(`mingw-w64-clang-x86_64-…` packages) if you want clang with libc++ as the only compiler.

Run the worker from the UCRT64 shell, where `make` and the compilers are on the `PATH`
and the Windows `PATH` (for `uvx`) still applies:

```sh
uvx plyforge-worker --url https://plyforge.example --token plfw_…
```

From PowerShell or a service, start it through MSYS2's launcher, which sets up the same
environment:

```powershell
C:\msys64\msys2_shell.cmd -ucrt64 -defterm -no-start -use-full-path -here -c "uvx plyforge-worker"
```

### macOS

Install the Xcode Command Line Tools (`xcode-select --install`), which give clang,
`make`, git and `llvm-profdata` (through `xcrun`), and uv
(`curl -LsSf https://astral.sh/uv/install.sh | sh`). Install Rust with
[rustup](https://rustup.rs) for Rust engines.

Apple's `make` is GNU make 3.81. An engine whose makefile needs GNU make 4 or later,
for example for `$(file …)`, needs Homebrew's (`brew install make`) on the `PATH` as
`make`: put `$(brew --prefix)/opt/make/libexec/gnubin` before `/usr/bin`.

## Running as a service

Start the worker once by hand with `--url` and `--token` so that it saves them. A
service then needs only `uvx plyforge-worker`. Services start with a short `PATH`, so
the systemd and launchd recipes set one that includes uv (`~/.local/bin`) and, for Rust
engines, cargo (`~/.cargo/bin`); the worker relaunches itself through `uvx` to update.
On Windows, MSYS2's launcher adds its tools to your Windows `PATH`. Each recipe
restarts the worker if it fails, and keeps it at normal priority:
[on a hybrid CPU](#hybrid-cpus) a low-priority process can be moved to the slow cores.

### systemd (Linux)

A user service, in `~/.config/systemd/user/plyforge-worker.service`:

```ini
[Unit]
Description=Plyforge worker

[Service]
ExecStart=%h/.local/bin/uvx plyforge-worker
Environment=PATH=%h/.local/bin:%h/.cargo/bin:/usr/local/bin:/usr/bin:/bin
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now plyforge-worker
sudo loginctl enable-linger "$USER"   # start at boot, not at your first login
journalctl --user -u plyforge-worker -f
```

### launchd (macOS)

A launch agent, in `~/Library/LaunchAgents/plyforge.worker.plist`. launchd doesn't
expand `~`, so replace `/Users/you` with your home directory:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>plyforge.worker</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/you/.local/bin/uvx</string>
    <string>plyforge-worker</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/Users/you/.local/bin:/Users/you/.cargo/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <dict>
    <key>SuccessfulExit</key>
    <false/>
  </dict>
  <!-- An app's resources rather than a background job's, which macOS keeps on the
       efficiency cores. -->
  <key>ProcessType</key>
  <string>Interactive</string>
  <key>StandardOutPath</key>
  <string>/Users/you/Library/Logs/plyforge-worker.log</string>
  <key>StandardErrorPath</key>
  <string>/Users/you/Library/Logs/plyforge-worker.log</string>
</dict>
</plist>
```

```sh
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/plyforge.worker.plist
tail -f ~/Library/Logs/plyforge-worker.log
```

A launch agent runs while you are logged in. To have the worker start after a reboot
with no one at the Mac, turn on automatic login.

### Task Scheduler (Windows)

In PowerShell run as administrator, register a task that starts the worker at boot
through MSYS2's launcher, whether or not you are signed in. It asks for your password,
which Task Scheduler needs to run the task while you are signed out:

```powershell
$action = New-ScheduledTaskAction -Execute 'C:\msys64\msys2_shell.cmd' `
    -Argument '-ucrt64 -defterm -no-start -use-full-path -c "uvx plyforge-worker >> ~/plyforge-worker.log 2>&1"'
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
# Normal priority: Task Scheduler's default, 7, is below normal.
$settings.Priority = 5
$me = Get-Credential "$env:USERDOMAIN\$env:USERNAME"
Register-ScheduledTask -TaskName 'Plyforge worker' -Action $action -Trigger $trigger `
    -Settings $settings -User $me.UserName `
    -Password $me.GetNetworkCredential().Password -RunLevel Limited
```

The log is `plyforge-worker.log` in your MSYS2 home directory
(`C:\msys64\home\<you>`). `Start-ScheduledTask 'Plyforge worker'` starts it now.

## Hybrid CPUs

On a CPU with fast and slow cores, such as Intel's P-cores and E-cores or Apple
silicon's performance and efficiency cores, the worker plays only on the fastest Core
class by default, on one CPU per physical core, leaving SMT siblings idle. Games and
benches then all run at the same speed, so the time control scales evenly and neither
engine of a game gets a slower core. The startup log says which CPUs it plays on and
what it leaves idle.

- `--cores all` plays on every Core class, fastest first. Each game stays on one CPU,
  but games on slow cores play weaker and slower than games on fast ones.
- `--threads N` plays on fewer CPUs; `--cpus 0,2,4-7` names them exactly, and is the
  only way to use SMT siblings.

On Linux and Windows the worker pins each game to its CPU. macOS can't pin, so there
the worker uses as many threads as the Mac has performance cores and leaves the
placement to macOS, which favours the performance cores for work at normal priority.
On every OS, keep the worker at normal priority, as the service recipes above do: a
background or low-priority process can be moved to the slow cores.

## Versions

A worker keeps to its instance's version by itself. When the instance is on another
version, the worker finishes the Batches it is playing and relaunches as
`uvx plyforge-worker@<instance version>` with the same arguments.
`plyforge-worker --no-auto-update` turns this off, and the worker saves the setting;
`--auto-update` turns it back on. A worker that stays behind keeps getting work for as
long as the instance accepts its protocol version, shown as "Out of date" on the
Workers page. Once the instance stops accepting it, every call the worker makes is
refused and it is shown as "Needs upgrade" until it is upgraded.

Each worker release pins its own fastchess release, which it downloads on first use
and checks against its hash.

## PGN uploads

When a test saves PGNs, the worker queues compressed games under `pgns/pending` in its
home directory. It uploads one Batch at a time while play continues and resumes after
a restart. Each instance has its own queue. If it exceeds 512 MiB, the worker logs a
warning and drops the oldest uploads until it fits. Missing games in the download have
no effect on reported results.

## The datagen command

A Datagen run has workers play an Engine's own self-play games and upload the positions as
Training data. For an engine to take part, it needs a datagen command that keeps to the
contract below, and its Engine on the instance needs a command template that says how to
call it, such as [mudskipper](https://github.com/prozn/mudskipper)'s:

```text
{exe} datagen 1 {games} {out} --seed {seed} {extra}
```

| Placeholder | What the worker puts there |
|---|---|
| `{exe}` | The engine it built. It must be the first word. |
| `{games}` | How many games to play |
| `{out}` | The absolute path of the file to write, which doesn't exist yet |
| `{seed}` | The seed, an unsigned 64-bit number in decimal |
| `{extra}` | The extra arguments set on the Engine or the run, such as node limits. It must be a word of its own, and becomes any number of words, or none. |

Every placeholder is needed. The template is split into words as a POSIX shell would,
quotes included, but no shell runs it: there are no variables, globs or pipes.

The command must:

- **Run on one thread.** The worker starts one process per thread it plays on, each pinned
  to its CPU where the system allows it, and gives it another Chunk when it is done.
- **Play exactly `{games}` games**, then stop by itself.
- **Write one [viriformat](https://github.com/cosmobobak/viriformat) 2.x file at `{out}`**, of
  those games and nothing else. A Chunk that isn't whole viriformat or holds another number
  of games is refused, and Blocks the worker from the run.
- **Exit with status 0**, and only when the file is complete. Any other status, or no file,
  Blocks the worker from the run. The instance keeps the end of what the
  command printed, to say why.
- **Give byte-identical output for the same seed, build and arguments.** Take all
  randomness from `{seed}`, and limit searches by nodes or depth, never by time. A Chunk
  that is lost is played again elsewhere from the same seed, so this is what keeps
  Training data free of overlaps and gaps.

It runs in a temporary directory that other Chunks share, so it shouldn't write any other
file. When the run reaches its target, the worker lets the Chunks being played finish and
uploads them, so the run ends with slightly more positions than asked for. It kills the
command, without warning, and drops what it had written when the run is paused or
cancelled, or the worker is disabled, loses its lease or shuts down.

A worker builds the engine with the run's Build profile and Network, as for a test, and
runs `<engine> bench` on every thread before it plays. A node count that doesn't match the
run's Bench Blocks the worker from the run. How fast the bench ran doesn't matter. A
finished Chunk is uploaded at once, and tried again for about a minute if the instance is
out of reach; then it is dropped, to be played again.

## Docker image

For Linux hosts, `worker/Dockerfile` builds a worker image with gcc, clang (with
`llvm-profdata`), rustup, make and git; `just worker-image` builds it. It has
auto-update off by default: rebuild it at the instance's version to update it, or see
the Dockerfile's comments to turn auto-update on.
