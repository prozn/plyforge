// The fetch function every generated API call goes through.
import type { ProblemDetail, ValidationIssue } from "./generated/model";

/** The header every request that changes something carries, which a cross-site form
 * can't send. */
export const CSRF_HEADER = { name: "X-Plyforge-CSRF", value: "1" } as const;

/** An error response from the server, carrying its RFC 9457 problem details. */
export class ApiProblem extends Error implements ProblemDetail {
  readonly type: string;
  readonly title: string;
  readonly status: number;
  readonly detail: string | null;
  readonly errors: ValidationIssue[];
  /** The problem as the server sent it, with any members an endpoint adds. */
  readonly body: object;

  constructor(problem: ProblemDetail & { errors?: ValidationIssue[] }) {
    super(problem.detail ?? problem.title);
    this.name = "ApiProblem";
    this.type = problem.type ?? "about:blank";
    this.title = problem.title;
    this.status = problem.status;
    this.detail = problem.detail ?? null;
    this.errors = problem.errors ?? [];
    this.body = problem;
  }
}

function isProblem(body: unknown): body is ProblemDetail {
  return (
    typeof body === "object" &&
    body !== null &&
    "title" in body &&
    typeof body.title === "string" &&
    "status" in body &&
    typeof body.status === "number"
  );
}

/** The problem an error response carries, or one made from its status. */
export async function problemOf(response: Response): Promise<ApiProblem> {
  const body: unknown = await response.json().catch(() => null);
  if (isProblem(body)) return new ApiProblem(body);
  return new ApiProblem({
    title: response.statusText || `HTTP ${response.status}`,
    status: response.status,
  });
}

/**
 * Sends a same-origin request with the session cookie and the CSRF header,
 * returns the parsed body, and throws an {@link ApiProblem} for error responses.
 */
export async function apiFetch<T>(url: string, options: RequestInit): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set(CSRF_HEADER.name, CSRF_HEADER.value);
  const response = await fetch(url, { ...options, headers, credentials: "same-origin" });
  if (!response.ok) throw await problemOf(response);
  const text = await response.text();
  // The generated client names T from the schema; the body is trusted to match it.
  return JSON.parse(text || "null");
}
