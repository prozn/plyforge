/** A whole number with thousands separators, such as `1,234,567`. */
export function count(n: number): string {
  return n.toLocaleString("en-US");
}

/** A fraction as a percentage to one decimal, such as `7.1%` for 0.0714. */
export function percent(fraction: number): string {
  return `${(fraction * 100).toFixed(1)}%`;
}

/** `part` as a percentage of `whole`, such as `7.1%`; null when `whole` is 0. */
export function share(part: number, whole: number): string | null {
  return whole === 0 ? null : percent(part / whole);
}

/** The day something happened, such as `7 Dec 2026`. */
export function dayLabel(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

/** When something happened, to the second, as the viewer's locale writes it. */
export function dateTime(iso: string): string {
  return new Date(iso).toLocaleString();
}
