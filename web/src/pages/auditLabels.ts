import type {
  AuditAction,
  AuditEntry,
  AuditSubject,
  BlockReason,
  DatagenBlockReason,
  Role,
} from "@/api/generated/model";
import { count } from "@/lib/format";
import { isVariant, VARIANT_LABELS } from "./bookLabels";
import { isPauseReason, PAUSE_REASON_LABELS } from "./datagenLabels";
import { FILE_STATE_LABELS, isFileState, shortHash, sizeLabel } from "./fileLabels";
import { isTestState, TEST_STATE_LABELS, testTypeLabel } from "./testLabels";
import { formatAuditSettingValue, isRecord, TEST_SETTING_AUDIT_LABELS } from "./testSettings";
import { ROLE_LABELS, ROLES } from "./userLabels";

/** What each entry records, as the audit log and a test's or Datagen run's History name it. */
export const ACTION_LABELS: Record<AuditAction, string> = {
  "test.created": "Test created",
  "test.paused": "Test paused",
  "test.resumed": "Test resumed",
  "test.edited": "Test edited",
  "test.finished": "Test finished",
  "test.cancelled": "Test cancelled",
  "test.deleted": "Test deleted",
  "test.verdict": "Verdict",
  "test.worker_blocked": "Worker Blocked",
  "test.worker_unblocked": "Worker let back",
  "test.pgns_deleted": "PGNs deleted",
  "datagen_run.created": "Datagen run created",
  "datagen_run.paused": "Datagen run paused",
  "datagen_run.resumed": "Datagen run resumed",
  "datagen_run.edited": "Datagen run edited",
  "datagen_run.finished": "Datagen run finished",
  "datagen_run.cancelled": "Datagen run cancelled",
  "datagen_run.worker_blocked": "Worker Blocked",
  "datagen_run.worker_unblocked": "Worker let back",
  "datagen_run.training_data_deleted": "Training data deleted",
  "engine.created": "Engine registered",
  "engine.edited": "Engine edited",
  "engine.archived": "Engine archived",
  "engine.unarchived": "Engine unarchived",
  "engine.credential_set": "Read credential set",
  "engine.credential_removed": "Read credential removed",
  "engine.fork_set": "Fork saved",
  "engine.fork_removed": "Fork removed",
  "engine.owner_added": "Owner added",
  "engine.owner_removed": "Owner removed",
  "engine.defaults_changed": "Engine test defaults changed",
  "engine.default_network_set": "Default Network set",
  "preset.created": "Preset added",
  "preset.edited": "Preset edited",
  "preset.deleted": "Preset deleted",
  "build_profile.created": "Build profile added",
  "build_profile.edited": "Build profile edited",
  "build_profile.deleted": "Build profile deleted",
  "instance.settings_changed": "Settings changed",
  "instance.defaults_changed": "Test defaults changed",
  "instance.sessions_ended": "Everyone signed out",
  "instance.tokens_revoked": "Every token revoked",
  "instance.links_revoked": "Every link revoked",
  "instance.secret_replaced": "Session secret replaced",
  "user.registered": "Account created",
  "user.approved": "Account approved",
  "user.rejected": "Account rejected",
  "user.role_changed": "Role changed",
  "user.datagen_granted": "Datagen permission granted",
  "user.datagen_revoked": "Datagen permission revoked",
  "user.deactivated": "Account deactivated",
  "user.reactivated": "Account reactivated",
  "user.password_reset_created": "Password-reset link made",
  "user.password_reset_used": "Password reset",
  "user.password_changed": "Password changed",
  "user.github_linked": "GitHub linked",
  "user.github_unlinked": "GitHub unlinked",
  "invite.created": "Invite created",
  "invite.revoked": "Invite revoked",
  "worker_token.created": "Worker token created",
  "worker_token.revoked": "Worker token revoked",
  "api_token.created": "API token created",
  "api_token.revoked": "API token revoked",
  "worker.registered": "Worker registered",
  "worker.pins_changed": "Engine pins changed",
  "worker.disabled": "Worker disabled",
  "worker.enabled": "Worker re-enabled",
  "book.created": "Book added",
  "book.deleted": "Book deleted",
  "book.restored": "Book restored",
  "network.created": "Network added",
  "network.deleted": "Network deleted",
  "network.restored": "Network restored",
  "webhook.created": "Webhook created",
  "webhook.edited": "Webhook edited",
  "webhook.deleted": "Webhook deleted",
  "webhook.secret_regenerated": "Webhook secret regenerated",
  "webhook.auto_disabled": "Webhook auto-disabled",
  "webhook.test_sent": "Webhook test event sent",
  "webhook.redelivered": "Webhook delivery sent again",
};

export const SUBJECT_LABELS: Record<AuditSubject, string> = {
  test: "Tests",
  datagen_run: "Datagen runs",
  engine: "Engines",
  instance: "Settings",
  user: "Accounts",
  invite: "Invites",
  worker_token: "Worker tokens",
  api_token: "API tokens",
  worker: "Workers",
  book: "Books",
  network: "Networks",
  webhook: "Webhooks",
};

const BLOCK_REASONS: Record<BlockReason | DatagenBlockReason, string> = {
  bench_mismatch: "bench mismatch",
  bench_failed: "bench failed",
  too_slow: "too slow",
  build_failed: "build failed",
  time_losses: "too many time losses",
  file_failed: "file failed",
  datagen_failed: "datagen failed",
  chunk_invalid: "failed the checks",
};

// As they read mid-sentence; the first in a line is capitalised.
const SETTING_LABELS: Record<string, string> = {
  ...TEST_SETTING_AUDIT_LABELS,
  open_registration: "open registration",
  public_view: "Public view",
  allow_search_engines: "allow search engines",
  github_sign_in: "GitHub sign-in",
  github_client_id: "GitHub client ID",
  github_client_secret: "GitHub client secret",
  max_book_mb: "Book size cap in MB",
  max_network_mb: "Network size cap in MB",
  pgn_retention_days: "PGN retention in days",
  pgn_max_mb: "PGN size cap in MB",
  training_data_retention_days: "Training data retention in days",
  training_data_max_mb: "Training data size limit in MB",
  training_data_cap_mb: "Training data cap in MB",
  role: "role",
  engines: "Engine pins",
  name: "name",
  slug: "slug",
  repo_url: "repository",
  default_base_ref: "default Base ref",
  reference_nps: "Reference NPS",
  build_dir: "build directory",
  make_targets: "make targets",
  make_variables: "make variables",
  network_make_variable: "network make variable",
  check_bench: "bench check",
  compilers: "compilers",
  cpu_flags: "CPU flags",
  oses: "operating systems",
  is_default: "default",
  default_profile: "default profile",
  default_network: "default Network",
  target_positions: "target positions",
  extra_args: "extra arguments",
  datagen_command: "datagen command",
  datagen_extra_args: "datagen extra arguments",
  datagen_build_profile: "datagen Build profile",
  credential: "credential",
  fork: "fork",
};

/** Who made the change: an account, perhaps with a write token, or the instance. */
export function actorLabel(entry: AuditEntry): string {
  if (entry.actor === null) return "Instance";
  return entry.token_label === null ? entry.actor : `${entry.actor} (token ${entry.token_label})`;
}

function text(value: unknown): string {
  if (value === null || value === undefined || value === "") return "none";
  if (typeof value === "boolean") return value ? "on" : "off";
  if (typeof value === "number") return count(value);
  return String(value);
}

function roleLabel(value: unknown): string {
  const role = ROLES.find((r: Role) => r === value);
  return role ? ROLE_LABELS[role] : text(value);
}

function capitalised(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

/** A setting's value as people read it: a role by its name, pins and lists as lists. */
function settingValue(key: string, value: unknown): string {
  if (key === "role") return roleLabel(value);
  if (key === "engines") return pins(value);
  // An Engine's default Network by its short hash: the log keeps no name, which may change.
  if (key === "default_network" && typeof value === "string") return shortHash(value);
  const formatted = formatAuditSettingValue(key, value);
  if (formatted !== undefined) return formatted;
  if (key === "compilers" && Array.isArray(value)) return value.map(compilerText).join(" then ");
  if (Array.isArray(value)) return value.length > 0 ? value.map(text).join(" ") : "none";
  return text(value);
}

function compilerText(value: unknown): string {
  if (!isRecord(value)) return text(value);
  return value.min_version
    ? `${text(value.compiler)} ${text(value.min_version)}+`
    : text(value.compiler);
}

/** A Build profile's changes, after the profile's name. */
function profileChanges(details: Record<string, unknown>): string {
  const { profile, renamed_in, ...rest } = details;
  const line = `${text(profile)}: ${changes(rest)}`;
  // The defaults and Presets a rename carried the new name into, by label.
  return isRecord(renamed_in) ? `${line}, also in ${Object.keys(renamed_in).join(", ")}` : line;
}

/** A test type's defaults, `SPRT: Time control 10+0.1 → 60+0.6`. */
function defaultsChanges(details: Record<string, unknown>): string {
  const { type, ...rest } = details;
  return `${testTypeLabel(text(type))}: ${changes(rest)}`;
}

/** A Preset by name, with what was set or changed in it, if anything. */
function presetChanges(details: Record<string, unknown>): string {
  const { preset, ...rest } = details;
  return Object.keys(rest).length === 0 ? text(preset) : `${text(preset)}: ${changes(rest)}`;
}

/** Each changed setting, `Name old → new`, or `Name set` for a credential. */
function changes(details: Record<string, unknown>): string {
  const parts = Object.entries(details).map(([key, value]) => {
    const name = SETTING_LABELS[key] ?? key;
    if (!isRecord(value)) return `${name} ${text(value)}`;
    return `${name} ${settingValue(key, value.from)} → ${settingValue(key, value.to)}`;
  });
  return capitalised(parts.join(", "));
}

/** What an Invite gives whoever joins by it: `Member, with the datagen permission`. */
function invited(details: Record<string, unknown>): string {
  const permission = details.datagen_permission === true ? ", with the datagen permission" : "";
  return `${roleLabel(details.role)}${permission}`;
}

function registered(details: Record<string, unknown>): string {
  const github = details.github === true ? ", with GitHub" : "";
  if (details.via === "setup") return `First admin${github}`;
  if (details.via === "open") return `Awaiting approval${github}`;
  return `By Invite as ${invited(details)}${github}`;
}

function deleted(details: Record<string, unknown>): string {
  // A pending test is Queued, as people read it.
  const state = isTestState(details.state)
    ? TEST_STATE_LABELS[details.state].toLowerCase()
    : text(details.state);
  const parts = [`#${text(details.id)}`, state];
  if (typeof details.verdict === "string") parts.push(details.verdict);
  if (isRecord(details.results)) parts.push(`${text(details.results.games)} games`);
  return parts.join(", ");
}

function apiToken(details: Record<string, unknown>): string {
  const scope = details.scope === "read" ? "Read-only" : "Read and write";
  const expires =
    typeof details.expires_at === "string"
      ? `expires ${details.expires_at.slice(0, 10)}`
      : "never expires";
  return `${scope}, ${expires}`;
}

/** A Book added: `PGN, 2 positions, FRC, from book.pgn`. */
function bookAdded(details: Record<string, unknown>): string {
  const positions = `${text(details.positions)} position${details.positions === 1 ? "" : "s"}`;
  const variant = isVariant(details.variant)
    ? VARIANT_LABELS[details.variant]
    : text(details.variant);
  return `${text(details.format).toUpperCase()}, ${positions}, ${variant}, from ${text(details.source)}`;
}

/** A Network added: `stub, 1.5 KB, from nn.bin`. */
function networkAdded(details: Record<string, unknown>): string {
  const size = typeof details.size === "number" ? sizeLabel(details.size) : text(details.size);
  return `${text(details.engine)}, ${size}, from ${text(details.source)}`;
}

/** A Book's or Network's change of state, whose states are the same: `File missing → Live`. */
function fileState(change: unknown): string {
  if (typeof change !== "object" || change === null) return "";
  if (!("from" in change) || !("to" in change)) return "";
  const label = (state: unknown) => (isFileState(state) ? FILE_STATE_LABELS[state] : text(state));
  return `${label(change.from)} → ${label(change.to)}`;
}

// A webhook's settings, as they read mid-sentence.
const WEBHOOK_SETTING_LABELS: Record<string, string> = {
  name: "name",
  url: "URL",
  format: "format",
  event_types: "events",
  engines: "Engine filter",
  test_types: "test-type filter",
  enabled: "on",
};

/** What a webhook edit changed: `Name chat → alerts, Engine filter any → stub`. */
function webhookChanges(details: Record<string, unknown>): string {
  const parts = Object.entries(details).map(([key, value]) => {
    const name = WEBHOOK_SETTING_LABELS[key] ?? key;
    // A URL is a credential: the log says only that it changed.
    if (value === "set") return `${name} changed`;
    if (!isRecord(value)) return `${name} ${text(value)}`;
    const shown = (v: unknown) =>
      Array.isArray(v) ? (v.length > 0 ? v.map(text).join(", ") : "any") : text(v);
    return `${name} ${shown(value.from)} → ${shown(value.to)}`;
  });
  return capitalised(parts.join(", "));
}

function pins(value: unknown): string {
  return Array.isArray(value) && value.length > 0 ? value.map(text).join(", ") : "Any Engine";
}

/** How many of each a `plyforge access` command took back: `1 API token, 2 worker tokens`. */
function counted(details: Record<string, unknown>, nouns: Record<string, string>): string {
  return Object.entries(nouns)
    .map(([key, noun]) => {
      const value = details[key];
      const n = typeof value === "number" ? value : 0;
      return `${count(n)} ${noun}${n === 1 ? "" : "s"}`;
    })
    .join(", ");
}

/** What an entry's details say, in a line; empty when the action says it all. */
export function entryDetail(entry: AuditEntry): string {
  const details: Record<string, unknown> = entry.details;
  switch (entry.action) {
    case "test.edited":
    case "datagen_run.edited":
    case "instance.settings_changed":
    case "user.role_changed":
    case "worker.pins_changed":
      return changes(details);
    case "test.verdict":
      return `${capitalised(text(details.verdict))} after ${text(details.pairs)} pairs`;
    case "test.finished":
      return entry.actor === null ? `At its last pair, after ${text(details.pairs)} pairs` : "";
    case "datagen_run.finished":
      return entry.actor === null ? `At its target, with ${text(details.positions)} positions` : "";
    case "datagen_run.paused":
      return isPauseReason(details.reason) ? PAUSE_REASON_LABELS[details.reason] : "";
    case "datagen_run.cancelled":
      return details.reason === "training_data_not_restored"
        ? "Its Training data wasn't in the restored backup"
        : "";
    case "datagen_run.training_data_deleted":
      return typeof details.bytes === "number" ? sizeLabel(details.bytes) : "";
    case "test.worker_blocked":
    case "datagen_run.worker_blocked": {
      const reason = Object.entries(BLOCK_REASONS).find(([key]) => key === details.reason);
      const why = `${text(details.worker)}: ${reason?.[1] ?? text(details.reason)}`;
      return typeof details.detail === "string" ? `${why} (${details.detail})` : why;
    }
    case "test.worker_unblocked":
    case "datagen_run.worker_unblocked":
      return `${text(details.worker)}, ${details.by === "restart" ? "when it restarted" : "by a retry"}`;
    case "test.created":
      return typeof details.title === "string" ? `“${details.title}”` : "";
    case "datagen_run.created":
      return `Target ${text(details.target_positions)} positions${details.priority ? `, priority ${text(details.priority)}` : ""}`;
    case "test.deleted":
      return deleted(details);
    case "user.registered":
      return registered(details);
    case "user.github_linked":
    case "user.github_unlinked":
      return `GitHub account ${text(details.github)}`;
    case "invite.created":
      return `As ${invited(details)}`;
    case "instance.sessions_ended":
      return counted(details, { sessions: "session" });
    case "instance.tokens_revoked":
      return counted(details, { api_tokens: "API token", worker_tokens: "worker token" });
    case "instance.links_revoked":
      return counted(details, { invites: "Invite", password_resets: "password-reset link" });
    case "api_token.created":
      return apiToken(details);
    case "worker.registered":
      return `With token ${text(details.token)}`;
    case "worker.disabled":
    case "worker.enabled":
      return `“${text(details.reason)}”, ${details.level === "owner" ? "as its owner" : "as an approver"}`;
    case "engine.created":
      return text(details.repo_url);
    case "webhook.created":
      return text(details.format) === "json" ? "Generic JSON" : capitalised(text(details.format));
    case "webhook.edited":
      return webhookChanges(details);
    case "webhook.redelivered":
      return `${text(details.type)} event ${text(details.event_id).slice(0, 8)}`;
    case "webhook.auto_disabled":
      return `Failing since ${text(details.failing_since).slice(0, 16).replace("T", " ")}`;
    case "engine.edited":
    case "engine.default_network_set":
    case "engine.fork_set":
    case "engine.fork_removed":
      return changes(details);
    case "engine.owner_added":
    case "engine.owner_removed":
      return text(details.owner);
    case "build_profile.created":
    case "build_profile.deleted":
      return text(details.name ?? details.profile);
    case "build_profile.edited":
      return profileChanges(details);
    case "instance.defaults_changed":
    case "engine.defaults_changed":
      return defaultsChanges(details);
    case "preset.created":
    case "preset.edited":
    case "preset.deleted":
      return presetChanges(details);
    case "book.created":
      return bookAdded(details);
    case "book.deleted":
      return fileState(details.state);
    case "book.restored": {
      const from = details.source == null ? "" : `from ${text(details.source)}`;
      return [fileState(details.state), from].filter(Boolean).join(", ");
    }
    case "network.created":
      return networkAdded(details);
    case "network.deleted": {
      const state = `${text(details.engine)}: ${fileState(details.state)}`;
      return details.is_default == null ? state : `${state}, no longer the default`;
    }
    case "network.restored": {
      const from = details.source == null ? "" : `from ${text(details.source)}`;
      const state = `${text(details.engine)}: ${fileState(details.state)}`;
      return [state, from].filter(Boolean).join(", ");
    }
    default:
      return "";
  }
}
