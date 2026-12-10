/** Slices `items` into an API page Response using `url`'s `limit` and `offset` params. */
export function pagedResponse<T>(url: URL, items: readonly T[]): Response {
  const limit = Number(url.searchParams.get("limit"));
  const offset = Number(url.searchParams.get("offset"));
  return Response.json({
    items: items.slice(offset, offset + limit),
    total: items.length,
    limit,
    offset,
  });
}
