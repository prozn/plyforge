// Signing in with GitHub is a page navigation through GitHub and back, not an API call:
// the server answers with redirects, and a problem on the way comes back to the page in
// `?github_error=<problem type>`.

const MESSAGES: Record<string, string> = {
  "github-disabled": "This instance doesn't offer GitHub sign-in.",
  "github-denied": "GitHub sign-in was cancelled.",
  "github-state-invalid": "That GitHub sign-in expired or was started elsewhere. Try again.",
  "github-failed": "GitHub couldn't confirm who you are. Try again, or ask an admin.",
  "account-deactivated": "An admin has deactivated this account.",
  "github-linked-elsewhere": "That GitHub account is linked to another account.",
  "github-already-linked": "Your account already has a GitHub account linked. Unlink it first.",
};

/** What went wrong with a GitHub sign-in, from the `github_error` the server sent back. */
export function githubErrorMessage(type: string | undefined): string | undefined {
  if (type === undefined) return undefined;
  return MESSAGES[type] ?? "GitHub sign-in failed. Try again.";
}

/**
 * Where to send the browser to sign in with GitHub, or with `link`, to link GitHub to the
 * signed-in account. An unlinked GitHub account comes back to register, with `invite`.
 */
export function githubStartUrl({ invite, link }: { invite?: string; link?: boolean }): string {
  const params = new URLSearchParams();
  if (invite !== undefined) params.set("invite", invite);
  if (link) params.set("link", "true");
  const query = params.toString();
  return `/auth/github/start${query ? `?${query}` : ""}`;
}

/** The `github_error` search parameter, as the routes validate it. */
export function githubErrorParam(search: Record<string, unknown>): string | undefined {
  return typeof search.github_error === "string" ? search.github_error : undefined;
}
