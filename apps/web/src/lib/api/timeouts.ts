// Request deadlines, apart from the client so tests that mock the client still see them.

/** Ordinary requests; a request that sends a file body gets the longer limit. */
export const DEFAULT_TIMEOUT_MS = 30_000;
export const UPLOAD_TIMEOUT_MS = 15 * 60_000;
/** Requests that wait on a model provider or tool; a provider may take ten minutes. */
export const PROVIDER_CALL_TIMEOUT_MS = 11 * 60_000;
