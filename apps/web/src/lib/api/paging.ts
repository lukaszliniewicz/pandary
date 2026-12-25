/** Add the cursor of the next page to a list path that may already have a query. */
export function nextPagePath(path: string, cursor: string): string {
  const separator = path.includes("?") ? "&" : "?";
  return `${path}${separator}cursor=${encodeURIComponent(cursor)}`;
}

/** Append a newly loaded page, dropping rows already shown (a row can move between reads). */
export function appendPage<T>(
  shown: T[],
  page: T[],
  key: (row: T) => string,
): T[] {
  const seen = new Set(shown.map(key));
  return [...shown, ...page.filter((row) => !seen.has(key(row)))];
}
