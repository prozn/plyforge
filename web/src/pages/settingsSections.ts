import type { Role } from "@/api/generated/model";
import { atLeast } from "./userLabels";

/** A Settings section: its path under Settings, sidebar label and the lowest role that sees it. */
function section<TPath extends `/${string}`>(path: TPath, label: string, role: Role) {
  return { path, to: `/settings${path}` as const, label, role };
}

/**
 * The Settings sections, in sidebar order. The router builds each section's route from its
 * entry, so the sidebar and the guard on a section's URL can't disagree.
 */
export const SETTINGS_SECTIONS = {
  engines: section("/engines", "Engines", "member"),
  books: section("/books", "Books", "member"),
  testDefaults: section("/test-defaults", "Test defaults", "admin"),
  storage: section("/storage", "Storage", "admin"),
  users: section("/users", "Users", "admin"),
  access: section("/access", "Access", "admin"),
  webhooks: section("/webhooks", "Webhooks", "admin"),
  auditLog: section("/audit-log", "Audit log", "approver"),
};

export type SettingsSection = (typeof SETTINGS_SECTIONS)[keyof typeof SETTINGS_SECTIONS];

/** The sections an account with `role` sees, in sidebar order. */
export function settingsSectionsFor(role: Role): SettingsSection[] {
  return Object.values(SETTINGS_SECTIONS).filter((entry) => atLeast(role, entry.role));
}

export const PUBLIC_ENGINES_PATH = SETTINGS_SECTIONS.engines.path;
export const PUBLIC_BOOKS_PATH = SETTINGS_SECTIONS.books.path;

export function enginesPath(member: boolean) {
  return member ? SETTINGS_SECTIONS.engines.to : PUBLIC_ENGINES_PATH;
}

/** The Engine page in Settings for members, and its standalone Public view URL. */
export function engineDetailsPath(member: boolean) {
  return `${enginesPath(member)}/$slug` as const;
}
