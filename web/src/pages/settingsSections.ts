import type { Role } from "@/api/generated/model";
import { ROLES } from "./userLabels";

/** The Settings sections in sidebar order, each with the lowest role that sees it. */
export const SETTINGS_SECTIONS = [
  { to: "/settings/engines", label: "Engines", role: "member" },
  { to: "/settings/books", label: "Books", role: "member" },
  { to: "/settings/test-defaults", label: "Test defaults", role: "admin" },
  { to: "/settings/storage", label: "Storage", role: "admin" },
  { to: "/settings/users", label: "Users", role: "admin" },
  { to: "/settings/audit-log", label: "Audit log", role: "approver" },
] as const satisfies readonly { to: string; label: string; role: Role }[];

export type SettingsPath = (typeof SETTINGS_SECTIONS)[number]["to"];

/** Whether `role` is `least` or above it. */
export function atLeast(role: Role, least: Role): boolean {
  return ROLES.indexOf(role) >= ROLES.indexOf(least);
}

/** The sections an account with `role` sees, in sidebar order. */
export function settingsSectionsFor(role: Role) {
  return SETTINGS_SECTIONS.filter((section) => atLeast(role, section.role));
}
