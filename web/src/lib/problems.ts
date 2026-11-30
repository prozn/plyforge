import { ApiProblem } from "@/api/fetcher";

function sentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/**
 * What went wrong, one message per line, ready to show beside a form. A validation
 * issue names its field by the form's label for it; a validator's own message is
 * already a sentence about the fields, so it goes out as it is.
 */
export function problemMessages(error: Error, labels: Record<string, string> = {}): string[] {
  if (!(error instanceof ApiProblem) || error.errors.length === 0) return [error.message];
  return error.errors.map((issue) => {
    if (issue.type === "value_error") return sentence(issue.msg);
    const field = issue.loc.findLast((part) => typeof part === "string" && part !== "body");
    if (typeof field !== "string") return sentence(issue.msg);
    return `${labels[field] ?? field}: ${sentence(issue.msg)}`;
  });
}
