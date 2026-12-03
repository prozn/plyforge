import { describe, expect, it } from "vitest";
import type { Book } from "@/api/generated/model";
import {
  blockedReason,
  defaultLabel,
  isInstanceDefault,
  mayDeleteBook,
  savedMessage,
  sizeLabel,
  uploadParams,
} from "./bookLabels";

function book(overrides: Partial<Book> = {}): Book {
  return {
    sha256: "0682a97b8894b110e5da836229ac9549582834d9500321b2e8f111edd40b09cc",
    state: "live",
    name: "Three moves",
    variant: "standard",
    format: "epd",
    positions: 3,
    size: 193,
    plies: null,
    filename: "book.epd",
    added_by: "bea",
    added_at: "2026-01-01T12:00:00Z",
    deleted_by: null,
    deleted_at: null,
    in_use_by: [],
    defaults: [],
    ...overrides,
  };
}

const INSTANCE = { kind: "instance", type: "sprt", engine: null, preset: null } as const;
const ENGINE = { kind: "engine", type: "fixed_games", engine: "stub", preset: null } as const;
const PRESET = { kind: "preset", type: null, engine: "stub", preset: "Openings" } as const;

describe("mayDeleteBook", () => {
  it("lets the member who added it, approvers and admins delete it", () => {
    expect(mayDeleteBook(book(), { username: "bea", role: "member" })).toBe(true);
    expect(mayDeleteBook(book(), { username: "cy", role: "member" })).toBe(false);
    expect(mayDeleteBook(book(), { username: "dee", role: "approver" })).toBe(true);
    expect(mayDeleteBook(book(), { username: "ada", role: "admin" })).toBe(true);
  });

  it("offers nothing for a Book already deleted", () => {
    expect(mayDeleteBook(book({ state: "deleted" }), { username: "ada", role: "admin" })).toBe(
      false,
    );
  });
});

describe("defaults", () => {
  it("names where a Book is a default", () => {
    expect(defaultLabel(INSTANCE)).toBe("Instance, SPRT");
    expect(defaultLabel(ENGINE)).toBe("stub, Fixed-games");
    expect(defaultLabel(PRESET)).toBe("stub, Preset Openings");
  });

  it("badges a Book the instance's defaults name", () => {
    expect(isInstanceDefault(book({ defaults: [INSTANCE] }))).toBe(true);
    expect(isInstanceDefault(book({ defaults: [ENGINE, PRESET] }))).toBe(false);
  });
});

describe("blockedReason", () => {
  it("is null while nothing uses the Book", () => {
    expect(blockedReason(book())).toBeNull();
  });

  it("says what to do about live tests and defaults first", () => {
    const test = { id: 4, title: "", state: "running" } as const;
    expect(blockedReason(book({ in_use_by: [test] }))).toBe(
      "Stop the test that uses it before deleting it.",
    );
    expect(blockedReason(book({ in_use_by: [test, { ...test, id: 5 }] }))).toBe(
      "Stop the 2 tests that use it before deleting it.",
    );
    expect(blockedReason(book({ defaults: [INSTANCE] }))).toBe(
      "Choose another Book in the defaults that name it before deleting it.",
    );
    expect(blockedReason(book({ in_use_by: [test], defaults: [ENGINE] }))).toBe(
      "Stop the test that uses it and choose another Book in the defaults that name it before deleting it.",
    );
  });
});

describe("sizeLabel", () => {
  it("gives bytes in binary units, as the size cap counts them", () => {
    expect(sizeLabel(193)).toBe("193 B");
    expect(sizeLabel(1536)).toBe("1.5 KB");
    expect(sizeLabel(12 * 1024 * 1024)).toBe("12 MB");
    expect(sizeLabel(3.25 * 1024 ** 3)).toBe("3.3 GB");
  });
});

describe("uploadParams", () => {
  it("sends plies only when given, and the file's name as its source", () => {
    expect(uploadParams({ name: " Openings ", variant: "frc", plies: "" }, "b.pgn")).toEqual({
      name: "Openings",
      variant: "frc",
      filename: "b.pgn",
    });
    expect(uploadParams({ name: "Openings", variant: "standard", plies: "8" }, "b.pgn")).toEqual({
      name: "Openings",
      variant: "standard",
      filename: "b.pgn",
      plies: 8,
    });
  });
});

describe("savedMessage", () => {
  it("says when the file was already here under another name", () => {
    expect(savedMessage({ name: "Openings" }, " Openings ")).toBe("Added Openings.");
    expect(savedMessage({ name: "Three moves" }, "Openings")).toBe(
      "This file is already here as Three moves, which is live again if it was deleted.",
    );
  });
});
