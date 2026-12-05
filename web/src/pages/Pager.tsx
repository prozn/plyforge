import { useEffect } from "react";
import { Button } from "@/components/ui/button";

/**
 * Previous and Next buttons for a list read `size` at a time, once it doesn't fit on one
 * page; Newer and Older for one that lists the newest first.
 */
export function Pager({
  page,
  size,
  onOffset,
  newestFirst = false,
}: {
  page: { total: number; offset: number } | undefined;
  size: number;
  onOffset: (offset: number) => void;
  newestFirst?: boolean;
}) {
  // A list that shrank past the page shown, as when its last row went elsewhere, goes
  // back to the last page it still has, rather than showing an empty one.
  const beyond = page !== undefined && page.offset > 0 && page.offset >= page.total;
  const lastPage = page === undefined ? 0 : Math.max(0, Math.ceil(page.total / size) - 1) * size;
  useEffect(() => {
    if (beyond) onOffset(lastPage);
  }, [beyond, lastPage, onOffset]);
  if (!page || page.total <= size) return null;
  const { offset, total } = page;
  const last = Math.min(offset + size, total);
  return (
    <div className="mt-3 flex items-center justify-end gap-2 text-sm">
      <span className="text-muted-foreground tabular-nums">
        {offset + 1}–{last} of {total}
      </span>
      <Button
        variant="outline"
        size="sm"
        disabled={offset === 0}
        onClick={() => onOffset(Math.max(0, offset - size))}
      >
        {newestFirst ? "Newer" : "Previous"}
      </Button>
      <Button
        variant="outline"
        size="sm"
        disabled={last >= total}
        onClick={() => onOffset(offset + size)}
      >
        {newestFirst ? "Older" : "Next"}
      </Button>
    </div>
  );
}
