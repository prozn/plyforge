import { describe, expect, it } from "vitest";
import { lockedSettings } from "./testSettings";

describe("lockedSettings", () => {
  it("locks priority and throughput for a member", () => {
    expect([...lockedSettings({ role: "member" })]).toEqual(["priority", "throughput"]);
  });

  it("locks them for a visitor who isn't signed in", () => {
    expect(lockedSettings(null).size).toBe(2);
  });

  it.each(["approver", "admin"] as const)("locks nothing for an %s", (role) => {
    expect(lockedSettings({ role }).size).toBe(0);
  });
});
