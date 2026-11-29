import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProblem, apiFetch } from "./fetcher";

function respondWith(response: Response) {
  const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("apiFetch", () => {
  it("sends the CSRF header and the session cookie", async () => {
    const fetchMock = respondWith(Response.json({ username: "ada" }));

    await apiFetch("/auth/sign-out", { method: "POST", headers: { "X-Extra": "1" } });

    const init = fetchMock.mock.calls[0]?.[1];
    const headers = new Headers(init?.headers);
    expect(headers.get("X-Plyforge-CSRF")).toBe("1");
    expect(headers.get("X-Extra")).toBe("1");
    expect(init?.credentials).toBe("same-origin");
  });

  it("returns the parsed body", async () => {
    respondWith(Response.json({ username: "ada" }));

    await expect(apiFetch("/api/v1/me", {})).resolves.toEqual({ username: "ada" });
  });

  it("returns null for 204 No Content", async () => {
    respondWith(new Response(null, { status: 204 }));

    await expect(apiFetch("/auth/sign-out", { method: "POST" })).resolves.toBeNull();
  });

  it("throws the problem details of an error response", async () => {
    respondWith(
      Response.json(
        {
          type: "invalid-credentials",
          title: "Unauthorized",
          status: 401,
          detail: "Wrong username or password.",
        },
        { status: 401, headers: { "Content-Type": "application/problem+json" } },
      ),
    );

    const error = await apiFetch("/auth/sign-in", { method: "POST" }).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiProblem);
    expect(error).toMatchObject({
      type: "invalid-credentials",
      status: 401,
      message: "Wrong username or password.",
    });
  });

  it("describes an error response that carries no problem details", async () => {
    respondWith(new Response("Bad Gateway", { status: 502, statusText: "Bad Gateway" }));

    await expect(apiFetch("/api/v1/me", {})).rejects.toMatchObject({
      type: "about:blank",
      status: 502,
      title: "Bad Gateway",
    });
  });
});
