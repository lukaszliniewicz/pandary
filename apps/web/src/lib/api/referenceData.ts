import { api } from "$lib/api/client";

/**
 * Node kinds, categories and attribute definitions change rarely but are read on
 * every record open. This keeps one copy per browser session: a new session or
 * workspace switch issues a new CSRF cookie, which empties the cache. Any write
 * to the paths that define them also empties it, whatever the write's outcome,
 * so a change made here or reported uncertain is read again. Editors that show
 * archived or management views read the server directly.
 */
const REFERENCE_WRITES = [
  "/api/v1/nodes/kinds",
  "/api/v1/metadata/",
  "/api/v1/import/records",
];
/** Also sent by the test setup, so no cached copy outlives a test. */
const REFERENCE_INVALIDATE_EVENT = "pandary:reference-invalidate";

const cache = new Map<string, Promise<unknown>>();
let sessionMarker: string | null = null;

function currentSessionMarker(): string | null {
  const prefix = "pandary_csrf=";
  for (const part of document.cookie.split(";")) {
    const value = part.trim();
    if (value.startsWith(prefix)) return value.slice(prefix.length);
  }
  return null;
}

if (typeof window !== "undefined") {
  window.addEventListener("pandary:write-settled", (event) => {
    const path = (event as CustomEvent<unknown>).detail;
    if (
      typeof path === "string" &&
      REFERENCE_WRITES.some((prefix) => path.startsWith(prefix))
    )
      cache.clear();
  });
  window.addEventListener(REFERENCE_INVALIDATE_EVENT, () => cache.clear());
}

/**
 * Read reference data through the session cache; callers get their own copy.
 * `fresh` reads the server again, for a caller that knows the copy is stale.
 */
export async function referenceData<T>(
  path: string,
  { fresh = false }: { fresh?: boolean } = {},
): Promise<T> {
  const marker = currentSessionMarker();
  if (marker !== sessionMarker) {
    sessionMarker = marker;
    cache.clear();
  }
  let entry = fresh ? undefined : cache.get(path);
  if (!entry) {
    const read = api<T>(path);
    entry = read;
    cache.set(path, read);
    // A failed read is not kept, so the next caller asks again.
    read.catch(() => {
      if (cache.get(path) === read) cache.delete(path);
    });
  }
  return structuredClone((await entry) as T);
}
