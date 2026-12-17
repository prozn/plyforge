// What Books and Networks share: one file store, by SHA-256, and the same states.
import type { BookState, NetworkState, StoredFiles } from "@/api/generated/model";
import { count } from "@/lib/format";

/** A Book's or Network's state: whether tests may choose it, or why not. */
export type FileState = BookState | NetworkState;

export const FILE_STATE_LABELS: Record<FileState, string> = {
  live: "Live",
  missing: "File missing",
  deleted: "Deleted",
};

export function isFileState(value: unknown): value is FileState {
  return typeof value === "string" && Object.hasOwn(FILE_STATE_LABELS, value);
}

/** A file by the start of its hash, where its name isn't known or kept. */
export function shortHash(sha256: string): string {
  return sha256.slice(0, 12);
}

const UNITS = ["B", "KB", "MB", "GB", "TB"];

/** Bytes in binary units with at most one decimal, as the size caps count them. */
export function sizeLabel(bytes: number): string {
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const shown = unit === 0 ? String(value) : String(Math.round(value * 10) / 10);
  return `${shown} ${UNITS[unit]}`;
}

/** The orphaned files no live record names: how many, and their bytes. */
export type Orphans = Pick<StoredFiles, "orphaned_files" | "orphaned_bytes">;

/** Orphaned files, such as `2 orphaned files, 1.5 KB`; null when none. */
export function orphanedLabel(stored: Orphans): string | null {
  const files = stored.orphaned_files;
  if (files === 0) return null;
  const noun = files === 1 ? "file" : "files";
  return `${count(files)} orphaned ${noun}, ${sizeLabel(stored.orphaned_bytes)}`;
}
