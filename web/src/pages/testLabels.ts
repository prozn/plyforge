import type {
  Test,
  TestAction,
  TestBook,
  TestNetwork,
  TestPgns,
  TestState,
  TestType,
  User,
} from "@/api/generated/model";
import { count } from "@/lib/format";
import { shortHash } from "./fileLabels";

export const TEST_TYPE_LABELS: Record<TestType, string> = {
  fixed_games: "Fixed-games",
  sprt: "SPRT",
  spsa: "SPSA",
};

function isTestType(value: string): value is TestType {
  return Object.hasOwn(TEST_TYPE_LABELS, value);
}

/** A test type's label, or `type` itself for one this page doesn't know. */
export function testTypeLabel(type: string): string {
  return isTestType(type) ? TEST_TYPE_LABELS[type] : type;
}

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** About how long `seconds` is, to the minute or, past a day, the hour; "–" if unknown. */
export function formatDuration(seconds: number | null): string {
  if (seconds === null) return "–";
  if (seconds < MINUTE) return "<1m";
  if (seconds < HOUR) return `${Math.floor(seconds / MINUTE)}m`;
  if (seconds < DAY) {
    return `${Math.floor(seconds / HOUR)}h ${Math.floor((seconds % HOUR) / MINUTE)}m`;
  }
  return `${Math.floor(seconds / DAY)}d ${Math.floor((seconds % DAY) / HOUR)}h`;
}

/** A signed number, an Elo to one decimal by default, with a true minus sign. */
export function signed(value: number, decimals = 1): string {
  const text = Math.abs(value).toFixed(decimals);
  return value < 0 && Number(text) !== 0 ? `−${text}` : `+${text}`;
}

export const VERDICT_LABELS: Record<NonNullable<Test["verdict"]>, string> = {
  passed: "Passed",
  failed: "Failed",
};

export const TEST_STATE_LABELS: Record<TestState, string> = {
  // Waiting for a worker: new, or resumed after a pause.
  pending: "Queued",
  running: "Running",
  paused: "Paused",
  finished: "Finished",
  cancelled: "Cancelled",
};

export function isTestState(value: unknown): value is TestState {
  return typeof value === "string" && Object.hasOwn(TEST_STATE_LABELS, value);
}

/** The test's state, or an SPRT's verdict once it has one. */
export function stateLabel(test: Pick<Test, "state" | "verdict">): string {
  return test.verdict ? VERDICT_LABELS[test.verdict] : TEST_STATE_LABELS[test.state];
}

/**
 * Whether a dashboard row shows the test's progress and trend: once it has played,
 * which a queued test has if it was resumed after a pause.
 */
export function showsProgress(test: {
  state: Test["state"];
  results: Pick<Test["results"], "games">;
}): boolean {
  return test.state !== "pending" || test.results.games > 0;
}

export type Viewer = Pick<User, "username" | "role">;

/**
 * Approvers and admins moderate the instance's work, and alone set its `approversOnly`
 * settings, priority and throughput.
 */
export function moderates(viewer: Pick<User, "role">): boolean {
  return viewer.role === "approver" || viewer.role === "admin";
}

/** Whether the viewer may control the test or Datagen run: its author, or an approver. */
export function mayControl(work: { author: string }, viewer: Viewer): boolean {
  return work.author === viewer.username || moderates(viewer);
}

/**
 * The actions the viewer may take from the test page header: those its state allows,
 * which the server lists, if they wrote the test or are an approver. Edit changes only
 * priority and throughput, so only those who may set them get it. The server enforces
 * the same rules.
 */
export function controlActions(
  test: Pick<Test, "author" | "actions">,
  viewer: Viewer,
): TestAction[] {
  if (!mayControl(test, viewer)) return [];
  return moderates(viewer) ? test.actions : test.actions.filter((a) => a !== "edit");
}

/**
 * Whether the viewer may retry a worker Blocked from the test or Datagen run: its author,
 * an Owner of its Engine, or an approver.
 */
export function mayRetry(work: { author: string }, owners: string[], viewer: Viewer): boolean {
  return mayControl(work, viewer) || owners.includes(viewer.username);
}

/**
 * The Book a test's games open from: its name, format and, for PGN, the plies played
 * from each game, with FRC marked; "None" for the start position.
 */
export function bookLabel(book: TestBook | null): string {
  if (book === null) return "None";
  const details: string[] = [book.format.toUpperCase()];
  if (book.format === "pgn")
    details.push(book.plies === null ? "every move" : `${book.plies} plies`);
  if (book.variant === "frc") details.push("FRC");
  return `${book.name} (${details.join(", ")})`;
}

/** A side's Network: its name and the start of its hash. */
export function networkLabel(network: TestNetwork): string {
  return `${network.name} (${shortHash(network.sha256)})`;
}

const MB = 1024 * 1024;

/**
 * What the test page shows of its PGNs: the games and size, once any
 * game is in; or that retention deleted them. Nothing before the first game.
 */
export function pgnsLabel(pgns: TestPgns): { summary: string } | { note: string } | null {
  if (pgns.deleted) return { note: "PGNs deleted" };
  if (pgns.games === 0) return null;
  return {
    summary: `PGNs (${count(pgns.games)} games, ${(pgns.bytes / MB).toFixed(1)} MB)`,
  };
}
