import { ApiTokenCreateExpiresInDays, type TokenScope } from "@/api/generated/model";

export const SCOPE_LABELS: Record<TokenScope, string> = { read: "Read", write: "Write" };

/** A token's time, or `Never` for one it hasn't happened at. */
export function formatTime(value: string | null): string {
  return value === null ? "Never" : new Date(value).toLocaleString();
}

/** The scope a `<select>` of scopes chose. */
export function scopeOf(value: FormDataEntryValue | null): TokenScope {
  return value === "write" ? "write" : "read";
}

/** The expiry a `<select>` of expiries chose: one of the allowed day counts, or null
 * for `never`. Anything else falls back to the default, 90 days. */
export function expiresInDays(value: FormDataEntryValue | null): ApiTokenCreateExpiresInDays {
  if (value === "never") return null;
  const days = Number(value);
  return (
    Object.values(ApiTokenCreateExpiresInDays).find((allowed) => allowed === days) ??
    ApiTokenCreateExpiresInDays.NUMBER_90
  );
}
