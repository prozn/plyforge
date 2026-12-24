// What the Storage page works out from the instance's storage totals and settings.
import type { DiskSpace, InstanceStorage } from "@/api/generated/model";
import { type Orphans, sizeLabel } from "./fileLabels";

export type DiskPart = "books" | "networks" | "pgns" | "other";

/** One part of the used space on the disk holding `/data`, in the order the bar draws them. */
export interface DiskShare {
  part: DiskPart;
  label: string;
  note: string;
  bytes: number;
}

/**
 * The used space on the disk, by what uses it: each kind of file Plyforge counts, then
 * everything else, which includes Training data, orphaned files, the operating system and anything else
 * on that disk.
 */
export function diskShares(storage: InstanceStorage): DiskShare[] {
  const { books, networks, pgns, disk } = storage;
  const counted = plyforgeBytes(storage);
  return [
    { part: "books", label: "Books", note: "Plain text", bytes: books.bytes },
    { part: "networks", label: "Networks", note: "As uploaded", bytes: networks.bytes },
    { part: "pgns", label: "PGNs", note: "Compressed", bytes: pgns.bytes },
    {
      part: "other",
      label: "Other",
      note: "Training data, orphaned files, the database and anything else on this disk",
      // Never below zero, should the disk be measured as files are added.
      bytes: Math.max(0, disk.total_bytes - disk.free_bytes - counted),
    },
  ];
}

/** What Plyforge's live Books, Networks and PGNs take together. */
export function plyforgeBytes({ books, networks, pgns }: InstanceStorage): number {
  return books.bytes + networks.bytes + pgns.bytes;
}

/** Free space is low under a tenth of the disk. */
export function isLowOnSpace({ total_bytes, free_bytes }: DiskSpace): boolean {
  return total_bytes > 0 && free_bytes / total_bytes < 0.1;
}

/** The orphaned files of every kind together. */
export function allOrphans({ books, networks, pgns }: InstanceStorage): Orphans {
  return {
    orphaned_files: books.orphaned_files + networks.orphaned_files + pgns.orphaned_files,
    orphaned_bytes: books.orphaned_bytes + networks.orphaned_bytes + pgns.orphaned_bytes,
  };
}

/** A limit typed in MB in larger units, such as `= 50 GB` for 51200; null under a GB or
 * when it isn't a number. */
export function mbEquivalent(text: string): string | null {
  const mb = Number(text.trim());
  if (text.trim() === "" || !Number.isFinite(mb) || mb < 1024) return null;
  return `= ${sizeLabel(mb * 1024 * 1024)}`;
}

/** The two limits that delete PGNs or Training data, each null when off. */
export interface Retention {
  days: number | null;
  maxMb: number | null;
}

/** Whether saving `after` may delete what `before` kept: a limit added or lowered. */
export function tightensRetention(before: Retention, after: Retention): boolean {
  const tighter = (was: number | null, now: number | null) =>
    now !== null && (was === null || now < was);
  return tighter(before.days, after.days) || tighter(before.maxMb, after.maxMb);
}
