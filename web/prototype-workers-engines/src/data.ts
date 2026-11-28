// PROTOTYPE, throwaway. Static fake instance data for the Workers and Engines pages. No persistence.

export type WorkerState = "playing" | "idle" | "offline" | "disabled";
export type CoreBadge = "Mixed core types" | "Topology unknown" | "Uneven speed";
export type VersionFlag = "Out of date" | "Needs upgrade" | null;

export interface Batch { id: number; test: number; testLabel: string; pairs: number; result: string; when: string; status: "ok" | "expired" | "running" }
export interface Block { test: number; testLabel: string; reason: string; detail: string; since: string }

export interface Worker {
  id: string;            // per-machine worker ID
  host: string;
  owner: string;
  token: string;         // worker token label
  state: WorkerState;
  disabled?: { by: string; reason: string; when: string };
  os: string;
  cpu: string;
  coreUse: string;       // "8 of 8P+16E cores"
  coreClasses: { name: string; count: number; inUse: number }[];
  cpuList: string;
  slotNps: number[];     // per-slot bench NPS
  badges: CoreBadge[];
  threads: number;
  memoryGb: number;
  syzygy: string | null;
  compilers: string[];
  flags: string[];
  version: string;
  versionFlag: VersionFlag;
  currentTest?: { id: number; label: string };
  nps: number;           // mean bench NPS
  factor: number;        // Reference NPS / bench NPS for the current test's engine
  lastSeen: string;
  firstSeen: string;
  games: { total: number; d7: number; d30: number };
  cpuHours: number;
  blocks: Block[];
  batches: Batch[];
}

export const SERVER_VERSION = "1.4.2";

const batches = (test: number, label: string, n: number, running = true): Batch[] =>
  Array.from({ length: n }, (_, i) => ({
    id: 88412 - i * 7, test: i < 3 ? test : test - 1 - Math.floor(i / 3), testLabel: i < 3 ? label : `#${test - 1 - Math.floor(i / 3)} SPRT`,
    pairs: i === 0 && running ? 31 : 64, result: i === 0 && running ? "in progress" : `${18 + (i * 5) % 9}-${15 + (i * 3) % 7}-${31 - (i % 4)} pairs`,
    when: i === 0 ? "now" : `${i * 15} min ago`, status: i === 0 && running ? "running" : i === 4 ? "expired" : "ok",
  }));

export const WORKERS: Worker[] = [
  {
    id: "w-7f3a91", host: "forge-01", owner: "prozn", token: "home-lab", state: "playing", os: "Linux 6.17 (Ubuntu 26.04)", cpu: "AMD Ryzen 9 9950X",
    coreUse: "16 of 16 cores", coreClasses: [{ name: "P", count: 16, inUse: 16 }], cpuList: "0-15", slotNps: Array(16).fill(0).map((_, i) => 1712000 + (i % 3) * 9000),
    badges: [], threads: 16, memoryGb: 64, syzygy: "6-man", compilers: ["clang++ 21.1", "g++ 15.2", "cargo 1.92"], flags: ["avx512f", "avx512vnni", "bmi2", "popcnt"],
    version: "1.4.2", versionFlag: null, currentTest: { id: 412, label: "#412 Obsidian SPRT" }, nps: 1718000, factor: 0.73, lastSeen: "4s ago", firstSeen: "2026-09-02",
    games: { total: 1_284_220, d7: 61_402, d30: 248_118 }, cpuHours: 9_812, blocks: [], batches: batches(412, "#412 Obsidian SPRT", 8),
  },
  {
    id: "w-c02e44", host: "dev-laptop", owner: "prozn", token: "home-lab", state: "playing", os: "Linux 6.16 (Fedora 43)", cpu: "Intel Core i9-14900HX",
    coreUse: "8 of 8P+16E cores", coreClasses: [{ name: "P", count: 8, inUse: 8 }, { name: "E", count: 16, inUse: 0 }], cpuList: "0,2,4,6,8,10,12,14",
    slotNps: [1402000, 1398000, 1405000, 1189000, 1401000, 1399000, 1396000, 1404000], badges: ["Uneven speed"], threads: 8, memoryGb: 32, syzygy: null,
    compilers: ["g++ 15.1", "clang++ 20.1"], flags: ["avx2", "bmi2", "popcnt"], version: "1.4.2", versionFlag: null, currentTest: { id: 412, label: "#412 Obsidian SPRT" },
    nps: 1374000, factor: 0.91, lastSeen: "11s ago", firstSeen: "2026-10-11", games: { total: 212_904, d7: 18_220, d30: 70_412 }, cpuHours: 1_640, blocks: [], batches: batches(412, "#412 Obsidian SPRT", 6),
  },
  {
    id: "w-91bb02", host: "mbp-m4", owner: "kasia", token: "kasia-macs", state: "playing", os: "macOS 26.1", cpu: "Apple M4 Pro",
    coreUse: "10 of 10P+4E cores", coreClasses: [{ name: "P", count: 10, inUse: 10 }, { name: "E", count: 4, inUse: 0 }], cpuList: "(macOS: not pinnable)",
    slotNps: Array(10).fill(1521000), badges: ["Topology unknown"], threads: 10, memoryGb: 48, syzygy: null, compilers: ["clang++ 17 (Xcode)", "cargo 1.92"], flags: ["neon", "dotprod"],
    version: "1.4.1", versionFlag: "Out of date", currentTest: { id: 410, label: "#410 Obsidian SPSA" }, nps: 1521000, factor: 0.82, lastSeen: "21s ago", firstSeen: "2026-08-20",
    games: { total: 640_118, d7: 22_040, d30: 101_334 }, cpuHours: 4_005, blocks: [], batches: batches(410, "#410 Obsidian SPSA", 6),
  },
  {
    id: "w-5d17a0", host: "epyc-box", owner: "tomr", token: "uni-cluster", state: "playing", os: "Linux 6.12 (Debian 13)", cpu: "AMD EPYC 9654 ×2",
    coreUse: "192 of 192 cores", coreClasses: [{ name: "P", count: 192, inUse: 192 }], cpuList: "0-191", slotNps: Array(192).fill(1088000), badges: [], threads: 192, memoryGb: 768,
    syzygy: "7-man", compilers: ["g++ 14.2", "clang++ 19.1"], flags: ["avx512f", "avx512vnni", "bmi2"], version: "1.4.2", versionFlag: null,
    currentTest: { id: 413, label: "#413 Obsidian SPRT" }, nps: 1088000, factor: 1.15, lastSeen: "2s ago", firstSeen: "2026-07-30", games: { total: 9_402_771, d7: 702_918, d30: 2_904_119 }, cpuHours: 88_420,
    blocks: [{ test: 413, testLabel: "#413 Obsidian SPRT", reason: "Build failing", detail: "clang++: error: unknown argument '-mno-avx512fp16'", since: "38 min ago" }], batches: batches(411, "#411 Fixed-games", 8),
  },
  {
    id: "w-a8e310", host: "win-desktop", owner: "kasia", token: "kasia-pc", state: "idle", os: "Windows 11 24H2", cpu: "Intel Core Ultra 9 285K",
    coreUse: "8 of 8P+16E cores", coreClasses: [{ name: "P", count: 8, inUse: 8 }, { name: "E", count: 16, inUse: 0 }], cpuList: "0-7", slotNps: Array(8).fill(1610000),
    badges: [], threads: 8, memoryGb: 64, syzygy: "6-man", compilers: ["g++ 15.2 (MSYS2 UCRT64)", "clang++ 21.1 (MSYS2 CLANG64)"], flags: ["avx2", "avx-vnni", "bmi2"],
    version: "1.4.2", versionFlag: null, nps: 1610000, factor: 0.78, lastSeen: "6s ago", firstSeen: "2026-10-01", games: { total: 330_002, d7: 0, d30: 41_920 }, cpuHours: 2_200,
    blocks: [{ test: 412, testLabel: "#412 Obsidian SPRT", reason: "Bench mismatch", detail: "expected 2846118, reported 2851007", since: "2 h ago" }, { test: 413, testLabel: "#413 Obsidian SPRT", reason: "Too many time losses", detail: "6.1% of games", since: "1 h ago" }],
    batches: batches(412, "#412 Obsidian SPRT", 5, false),
  },
  {
    id: "w-33f0cd", host: "rpi5-a", owner: "tomr", token: "uni-cluster", state: "idle", os: "Linux 6.12 (Raspberry Pi OS)", cpu: "Cortex-A76 ×4",
    coreUse: "4 of 4 cores", coreClasses: [{ name: "P", count: 4, inUse: 4 }], cpuList: "0-3", slotNps: [302000, 301000, 299000, 300000], badges: [], threads: 4, memoryGb: 8, syzygy: null,
    compilers: ["g++ 14.2"], flags: ["neon", "dotprod"], version: "1.3.9", versionFlag: "Needs upgrade", nps: 300500, factor: 4.16, lastSeen: "40s ago", firstSeen: "2026-09-14",
    games: { total: 12_044, d7: 0, d30: 0 }, cpuHours: 640, blocks: [], batches: [],
  },
  {
    id: "w-e4419b", host: "old-xeon", owner: "dmitri", token: "garage", state: "disabled", disabled: { by: "prozn (Approver)", reason: "Crashing engines under load, RAM fault suspected", when: "2026-11-26" },
    os: "Linux 6.8 (Ubuntu 24.04)", cpu: "Intel Xeon E5-2690 v4 ×2", coreUse: "28 of 28 cores", coreClasses: [{ name: "P", count: 28, inUse: 28 }], cpuList: "0-27",
    slotNps: Array(28).fill(702000), badges: [], threads: 28, memoryGb: 128, syzygy: "6-man", compilers: ["g++ 13.3"], flags: ["avx2", "bmi2"], version: "1.4.2", versionFlag: null,
    nps: 702000, factor: 1.78, lastSeen: "1 min ago", firstSeen: "2026-06-11", games: { total: 3_120_400, d7: 0, d30: 410_220 }, cpuHours: 30_110, blocks: [], batches: batches(405, "#405 Obsidian SPRT", 4, false),
  },
  {
    id: "w-0b7c52", host: "vm-cloud-3", owner: "dmitri", token: "garage", state: "playing", os: "Linux 6.14", cpu: "Unknown (KVM)", coreUse: "16 of 16 cores",
    coreClasses: [{ name: "?", count: 16, inUse: 16 }], cpuList: "0-15", slotNps: Array(16).fill(0).map((_, i) => (i < 8 ? 1290000 : 1120000)), badges: ["Topology unknown", "Mixed core types"],
    threads: 16, memoryGb: 32, syzygy: null, compilers: ["g++ 14.2"], flags: ["avx2", "bmi2"], version: "1.4.2", versionFlag: null, currentTest: { id: 411, label: "#411 Halcyon Fixed-games" },
    nps: 1205000, factor: 1.04, lastSeen: "9s ago", firstSeen: "2026-11-20", games: { total: 40_120, d7: 40_120, d30: 40_120 }, cpuHours: 290, blocks: [], batches: batches(411, "#411 Halcyon Fixed-games", 5),
  },
  {
    id: "w-61d2e8", host: "forge-02", owner: "prozn", token: "home-lab (revoked)", state: "offline", os: "Linux 6.17 (Ubuntu 26.04)", cpu: "AMD Ryzen 7 7700",
    coreUse: "8 of 8 cores", coreClasses: [{ name: "P", count: 8, inUse: 8 }], cpuList: "0-7", slotNps: Array(8).fill(1490000), badges: [], threads: 8, memoryGb: 32, syzygy: null,
    compilers: ["g++ 15.2"], flags: ["avx512f", "bmi2"], version: "1.4.0", versionFlag: "Out of date", nps: 1490000, factor: 0.84, lastSeen: "12 days ago", firstSeen: "2026-07-02",
    games: { total: 801_200, d7: 0, d30: 12_000 }, cpuHours: 6_100, blocks: [], batches: [],
  },
];

// ------------------------------------------------------------------- engines

export interface BuildProfile {
  name: string; dir: string; makeArgs: string; compilers: string[]; cpu: string[]; os: string[]; networkVar: string | null; refNps: number; benchCheck: boolean; isDefault?: boolean;
}
export interface Network { name: string; sha: string; size: string; added: string; by: string; isDefault?: boolean; missing?: boolean; usedBy: number }
export interface Preset { name: string; type: "SPRT" | "Fixed-games" | "SPSA" | "Any"; values: string[] }
export interface DefaultRow { key: string; value: string; source: "Instance" | "Engine" }
export interface Engine {
  name: string; repo: string; host: string; private: boolean; credential: "set" | "needed" | "none"; forks: { user: string; url: string }[];
  owners: string[]; archived?: boolean; created: string; tests: { running: number; queued: number; total: number }; lastTest: string;
  profiles: BuildProfile[]; networks: Network[]; presets: Preset[];
  defaults: Record<"SPRT" | "Fixed-games" | "SPSA" | "Per side", DefaultRow[]>;
  recent: { id: number; label: string; result: string; tone: "pass" | "fail" | "run" | "neutral" }[];
}

export const ENGINES: Engine[] = [
  {
    name: "Obsidian", repo: "github.com/obsidian-chess/obsidian", host: "GitHub", private: false, credential: "none",
    forks: [{ user: "prozn", url: "github.com/prozn/obsidian" }, { user: "kasia", url: "github.com/kasia-k/obsidian" }], owners: ["prozn", "kasia"], created: "2026-06-02",
    tests: { running: 3, queued: 2, total: 412 }, lastTest: "6 min ago",
    profiles: [
      { name: "release", dir: "src", makeArgs: "make -j EXE={exe} ARCH=native", compilers: ["clang++", "g++"], cpu: ["popcnt", "bmi2"], os: ["Linux", "Windows", "macOS"], networkVar: "EVALFILE", refNps: 1_250_000, benchCheck: true, isDefault: true },
      { name: "tune", dir: "src", makeArgs: "make -j EXE={exe} ARCH=native TUNE=1", compilers: ["clang++"], cpu: ["popcnt"], os: ["Linux", "Windows", "macOS"], networkVar: "EVALFILE", refNps: 1_250_000, benchCheck: false },
    ],
    networks: [
      { name: "obs-2611-l1-1536", sha: "5af11540bbfe8a62d3c4e12f0b9a7d33e1c0aa4b98e5ff2c71d04a6e9c3b8810", size: "61.2 MB", added: "2026-11-12", by: "kasia", isDefault: true, usedBy: 14 },
      { name: "obs-2610-l1-1024", sha: "c7d21e04a9f3b2c51e86a07d4f2290b13e5dd8c47a0f6b2e19d5c3a8ffe20417", size: "40.9 MB", added: "2026-10-03", by: "prozn", usedBy: 3 },
      { name: "obs-2608-exp", sha: "0e4b7aa3c19d2f85b6e1c0d97a3f42e8b5c6d1a09f7e3b24c8d5a6f1e0b9c372", size: "40.9 MB", added: "2026-08-21", by: "prozn", missing: true, usedBy: 0 },
    ],
    presets: [
      { name: "STC", type: "SPRT", values: ["tc=10+0.1", "bounds=[0, 2]", "threads=1", "hash=16"] },
      { name: "LTC", type: "SPRT", values: ["tc=60+0.6", "bounds=[0.5, 2.5]", "threads=1", "hash=64"] },
      { name: "SMP", type: "SPRT", values: ["tc=10+0.1", "threads=8", "hash=128", "bounds=[0, 2]"] },
      { name: "Tune 40k", type: "SPSA", values: ["tc=8+0.08", "iterations=40000", "A=4000"] },
    ],
    defaults: {
      SPRT: [{ key: "Time control", value: "10+0.1", source: "Engine" }, { key: "Bounds", value: "[0, 2] nElo", source: "Engine" }, { key: "α / β", value: "0.05 / 0.05", source: "Instance" }, { key: "Book", value: "UHO_Lichess_4852_v1.epd", source: "Engine" }],
      "Fixed-games": [{ key: "Time control", value: "10+0.1", source: "Instance" }, { key: "Games", value: "20000", source: "Engine" }, { key: "Book", value: "UHO_Lichess_4852_v1.epd", source: "Engine" }],
      SPSA: [{ key: "Time control", value: "8+0.08", source: "Engine" }, { key: "α / γ", value: "0.602 / 0.101", source: "Instance" }, { key: "Pairs per Perturbation", value: "8", source: "Instance" }, { key: "Book", value: "8moves_v3.epd", source: "Instance" }],
      "Per side": [{ key: "Build profile", value: "release", source: "Engine" }, { key: "Network", value: "obs-2611-l1-1536", source: "Engine" }, { key: "Threads", value: "1", source: "Instance" }, { key: "Hash", value: "16 MB", source: "Instance" }],
    },
    recent: [{ id: 412, label: "#412 lmr-tweak", result: "LLR 1.84", tone: "run" }, { id: 409, label: "#409 history-gravity", result: "passed +3.1", tone: "pass" }, { id: 407, label: "#407 nmp-depth", result: "failed −1.2", tone: "fail" }, { id: 406, label: "#406 tt-aging", result: "passed +1.9", tone: "pass" }],
  },
  {
    name: "Halcyon", repo: "gitlab.com/halcyon/halcyon-rs", host: "GitLab", private: true, credential: "needed", forks: [{ user: "tomr", url: "gitlab.com/tomr/halcyon-rs" }],
    owners: ["tomr"], created: "2026-11-25", tests: { running: 1, queued: 0, total: 9 }, lastTest: "2 h ago",
    profiles: [{ name: "release", dir: ".", makeArgs: "make EXE={exe}", compilers: ["cargo"], cpu: ["popcnt"], os: ["Linux", "macOS"], networkVar: "EVALFILE", refNps: 900_000, benchCheck: true, isDefault: true }],
    networks: [{ name: "hal-v7", sha: "9b1e44c2d0f7a35e8c6b21d4f0e9a7c3b5d8e2f1a4c6b9d0e3f7a2c5b8d1e4f6", size: "22.4 MB", added: "2026-11-25", by: "tomr", isDefault: true, missing: true, usedBy: 0 }],
    presets: [{ name: "STC", type: "Any", values: ["tc=8+0.08", "hash=16"] }],
    defaults: {
      SPRT: [{ key: "Time control", value: "8+0.08", source: "Engine" }, { key: "Bounds", value: "[0, 3] nElo", source: "Engine" }, { key: "α / β", value: "0.05 / 0.05", source: "Instance" }, { key: "Book", value: "8moves_v3.epd", source: "Instance" }],
      "Fixed-games": [{ key: "Time control", value: "10+0.1", source: "Instance" }, { key: "Games", value: "10000", source: "Instance" }, { key: "Book", value: "8moves_v3.epd", source: "Instance" }],
      SPSA: [{ key: "Time control", value: "10+0.1", source: "Instance" }, { key: "α / γ", value: "0.602 / 0.101", source: "Instance" }, { key: "Pairs per Perturbation", value: "8", source: "Instance" }, { key: "Book", value: "8moves_v3.epd", source: "Instance" }],
      "Per side": [{ key: "Build profile", value: "release", source: "Engine" }, { key: "Network", value: "hal-v7", source: "Engine" }, { key: "Threads", value: "1", source: "Instance" }, { key: "Hash", value: "16 MB", source: "Instance" }],
    },
    recent: [{ id: 411, label: "#411 fixed 10k", result: "61% done", tone: "run" }, { id: 398, label: "#398 qsearch-see", result: "failed −4.0", tone: "fail" }],
  },
  {
    name: "Pebble", repo: "github.com/dmitri/pebble", host: "GitHub", private: false, credential: "none", forks: [], owners: ["dmitri"], archived: true, created: "2026-06-20",
    tests: { running: 0, queued: 0, total: 57 }, lastTest: "2026-09-01",
    profiles: [{ name: "release", dir: "src", makeArgs: "make -j EXE={exe}", compilers: ["g++"], cpu: ["popcnt"], os: ["Linux", "Windows"], networkVar: null, refNps: 2_100_000, benchCheck: true, isDefault: true }],
    networks: [], presets: [],
    defaults: { SPRT: [], "Fixed-games": [], SPSA: [], "Per side": [{ key: "Build profile", value: "release", source: "Engine" }] },
    recent: [{ id: 301, label: "#301 eval-tune", result: "passed +6.4", tone: "pass" }],
  },
];

export interface Book { name: string; sha: string; positions: number; size: string; added: string; by: string; source: string; instanceDefault?: boolean; usedBy: string[]; missing?: boolean }
export const BOOKS: Book[] = [
  { name: "UHO_Lichess_4852_v1.epd", sha: "a1f3e9c0d27b4e8f9c1a6d5b3e2f0a7c8d9e1b4f6a3c5e7d9b0f2a4c6e8d1b3f", positions: 2_632_036, size: "142 MB", added: "2026-06-02", by: "prozn", source: "github.com/official-stockfish/books", usedBy: ["Obsidian (SPRT, Fixed-games)"] },
  { name: "8moves_v3.epd", sha: "3c8e1a5f7b9d2c4e6a8f0b1d3e5c7a9f2b4d6e8a0c1f3b5d7e9a2c4f6b8d0e1a", positions: 32_000, size: "1.6 MB", added: "2026-06-02", by: "prozn", source: "upload", instanceDefault: true, usedBy: ["Instance default", "Halcyon"] },
  { name: "Pohl.epd", sha: "f0e1d2c3b4a5968778695a4b3c2d1e0f1a2b3c4d5e6f708192a3b4c5d6e7f809", positions: 6_000, size: "0.3 MB", added: "2026-07-10", by: "kasia", source: "upload", usedBy: [] },
];

export const short = (sha: string) => sha.slice(0, 12);
export const fmtNps = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : `${Math.round(n / 1e3)}k`);
