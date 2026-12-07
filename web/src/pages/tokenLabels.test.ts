import { describe, expect, it } from "vitest";
import { expiresInDays, scopeOf } from "./tokenLabels";

describe("expiresInDays", () => {
  it("passes the allowed day counts through", () => {
    expect([30, 90, 365].map((days) => expiresInDays(String(days)))).toEqual([30, 90, 365]);
  });

  it("is null for a token that never expires", () => {
    expect(expiresInDays("never")).toBeNull();
  });

  it("falls back to 90 days for anything else", () => {
    expect([expiresInDays("7"), expiresInDays(null)]).toEqual([90, 90]);
  });
});

describe("scopeOf", () => {
  it("is read unless write was chosen", () => {
    expect([scopeOf("write"), scopeOf("read"), scopeOf(null)]).toEqual(["write", "read", "read"]);
  });
});
