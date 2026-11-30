const count = (n: number) => n.toLocaleString("en-US");

/**
 * The note under a side's Bench field: where the expected bench comes from, given what
 * was typed and the commit's `Bench:` line (null when it has none, undefined while it
 * isn't known yet). A warning when the two differ, or when there is neither.
 */
export function benchNote(
  typed: string,
  commit: number | null | undefined,
): { text: string; warning: boolean } | null {
  if (commit === undefined) return null;
  const given = typed.trim();
  if (commit === null) {
    return given
      ? { text: "The commit has no Bench: line.", warning: false }
      : { text: "The commit has no Bench: line. Type its bench.", warning: true };
  }
  if (!given) return { text: `From the commit: Bench ${count(commit)}.`, warning: false };
  if (Number(given) === commit) return { text: "Matches the commit.", warning: false };
  return {
    text: `The commit says Bench ${count(commit)}. The bench typed here wins.`,
    warning: true,
  };
}
