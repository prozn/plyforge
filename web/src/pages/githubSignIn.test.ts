import { describe, expect, it } from "vitest";
import { githubErrorMessage, githubStartUrl } from "./githubSignIn";

describe("githubErrorMessage", () => {
  it("is quiet without an error", () => {
    expect(githubErrorMessage(undefined)).toBeUndefined();
  });

  it("explains a known problem", () => {
    expect(githubErrorMessage("github-linked-elsewhere")).toBe(
      "That GitHub account is linked to another account.",
    );
  });

  it("falls back for a problem it doesn't know", () => {
    expect(githubErrorMessage("something-new")).toBe("GitHub sign-in failed. Try again.");
  });
});

describe("githubStartUrl", () => {
  it("starts a plain sign-in", () => {
    expect(githubStartUrl({})).toBe("/auth/github/start");
  });

  it("carries an Invite through GitHub", () => {
    expect(githubStartUrl({ invite: "a b" })).toBe("/auth/github/start?invite=a+b");
  });

  it("asks to link", () => {
    expect(githubStartUrl({ link: true })).toBe("/auth/github/start?link=true");
  });
});
