import type {
  Book,
  BookDefault,
  BookState,
  BookVariant,
  TestType,
  UploadBookParams,
  User,
} from "@/api/generated/model";

const TYPE_LABELS: Record<TestType, string> = {
  fixed_games: "Fixed-games",
  sprt: "SPRT",
  spsa: "SPSA",
};

export const BOOK_STATE_LABELS: Record<BookState, string> = {
  live: "Live",
  missing: "File missing",
  deleted: "Deleted",
};

export function isBookState(value: unknown): value is BookState {
  return typeof value === "string" && Object.hasOwn(BOOK_STATE_LABELS, value);
}

export const VARIANT_LABELS: Record<BookVariant, string> = { standard: "Standard", frc: "FRC" };

export function isVariant(value: unknown): value is BookVariant {
  return value === "standard" || value === "frc";
}

/** What the form says once an upload is saved: a file already here keeps its Book's name,
 * and a deleted one comes back. */
export function savedMessage(saved: Pick<Book, "name">, typedName: string): string {
  if (saved.name === typedName.trim()) return `Added ${saved.name}.`;
  return `This file is already here as ${saved.name}, which is live again if it was deleted.`;
}

/** The member who added a Book, approvers and admins delete it, while it isn't deleted. */
export function mayDeleteBook(book: Book, viewer: Pick<User, "username" | "role">): boolean {
  if (book.state === "deleted") return false;
  return book.added_by === viewer.username || viewer.role !== "member";
}

/** Where a Book is a default: `Instance, SPRT`, `stub, Fixed-games` or `stub, Preset Fast`. */
export function defaultLabel(use: BookDefault): string {
  const owner = use.engine ?? "Instance";
  const what = use.type === null ? `Preset ${use.preset ?? ""}` : TYPE_LABELS[use.type];
  return `${owner}, ${what}`;
}

/** Whether the instance's own defaults name the Book, which the list badges. */
export function isInstanceDefault(book: Pick<Book, "defaults">): boolean {
  return book.defaults.some((use) => use.kind === "instance");
}

/** What has to happen before a Book may be deleted, or null if nothing does. */
export function blockedReason(book: Pick<Book, "in_use_by" | "defaults">): string | null {
  const steps: string[] = [];
  const tests = book.in_use_by.length;
  if (tests === 1) steps.push("stop the test that uses it");
  if (tests > 1) steps.push(`stop the ${tests} tests that use it`);
  if (book.defaults.length > 0) steps.push("choose another Book in the defaults that name it");
  if (steps.length === 0) return null;
  const joined = steps.join(" and ");
  return `${joined.charAt(0).toUpperCase()}${joined.slice(1)} before deleting it.`;
}

const UNITS = ["B", "KB", "MB", "GB", "TB"];

/** Bytes in binary units with at most one decimal, as the size cap counts them. */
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

/** What the upload form gives. */
export interface BookForm {
  name: string;
  variant: BookVariant;
  // Empty for every move; PGN only.
  plies: string;
}

/** The query an upload sends: plies only when given, and the file's name as its source. */
export function uploadParams(form: BookForm, filename: string): UploadBookParams {
  const params: UploadBookParams = { name: form.name.trim(), variant: form.variant, filename };
  const plies = form.plies.trim();
  if (plies !== "") params.plies = Number(plies);
  return params;
}
