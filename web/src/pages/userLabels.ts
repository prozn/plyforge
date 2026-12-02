import type { Role } from "@/api/generated/plyforge";

// Lowest first: each role may do all the one before it may.
export const ROLES = ["member", "approver", "admin"] as const satisfies readonly Role[];

export const ROLE_LABELS: Record<Role, string> = {
  member: "Member",
  approver: "Approver",
  admin: "Admin",
};

/** The role a `<select>` of `ROLES` chose. */
export function roleOf(value: FormDataEntryValue | null): Role {
  return ROLES.find((role) => role === value) ?? "member";
}
