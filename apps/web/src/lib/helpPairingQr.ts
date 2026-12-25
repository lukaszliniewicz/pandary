/** The Android parser has the same ceiling; do not allocate unbounded response text in Help. */
export const MAX_PUBLIC_PAIRING_URI_BYTES = 16 * 1024;

export async function fetchPublicPairingUri(
  fetcher: typeof fetch,
  signal?: AbortSignal,
): Promise<string | null> {
  const response = await fetcher("/pandary-pairing.txt", {
    headers: { Accept: "text/plain" },
    signal,
  });
  if (!response.ok) return null;
  if (
    !response.headers
      .get("content-type")
      ?.toLowerCase()
      .startsWith("text/plain")
  ) {
    return null;
  }

  const contentLength = response.headers.get("content-length");
  if (
    contentLength !== null &&
    Number(contentLength) > MAX_PUBLIC_PAIRING_URI_BYTES
  ) {
    return null;
  }
  if (response.body === null) return null;

  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let length = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      length += value.byteLength;
      if (length > MAX_PUBLIC_PAIRING_URI_BYTES) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }

  const bytes = new Uint8Array(length);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  const text = (() => {
    try {
      return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    } catch {
      return null;
    }
  })();
  if (text === null) return null;
  return text.startsWith("pandary://pair/") ? text : null;
}
