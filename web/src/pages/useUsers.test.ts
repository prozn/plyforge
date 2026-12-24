import { afterEach, describe, expect, it, vi } from "vitest";
import type { User } from "@/api/generated/model";
import { pagedResponse } from "@/api/pagedResponse";
import { listAllUsers } from "./useUsers";

afterEach(() => {
  vi.unstubAllGlobals();
});

function user(n: number): User {
  return {
    username: `user-${n}`,
    role: "member",
    status: "active",
    datagen_permission: false,
  };
}

describe("every User", () => {
  it("is read page by page, past the API's page size", async () => {
    const all = Array.from({ length: 450 }, (_, n) => user(n));
    const fetchMock = vi.fn<typeof fetch>(async (input) =>
      pagedResponse(new URL(String(input), "http://plyforge.test"), all),
    );
    vi.stubGlobal("fetch", fetchMock);

    const users = await listAllUsers();

    expect(users.map((u) => u.username)).toEqual(all.map((u) => u.username));
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});
