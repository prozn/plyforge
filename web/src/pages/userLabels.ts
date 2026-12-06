import type { Role } from "@/api/generated/model";

// Lowest first: each role may do all the one before it may.
export const ROLES = ["member", "approver", "admin"] as const satisfies readonly Role[];

export const ROLE_LABELS: Record<Role, string> = {
  member: "Member",
  approver: "Approver",
  admin: "Admin",
};

/** Whether `role` is `least` or above it. */
export function atLeast(role: Role, least: Role): boolean {
  return ROLES.indexOf(role) >= ROLES.indexOf(least);
}

/** The role a `<select>` of `ROLES` chose. */
export function roleOf(value: FormDataEntryValue | null): Role {
  return ROLES.find((role) => role === value) ?? "member";
}
