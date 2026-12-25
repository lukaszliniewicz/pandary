import { DEFAULT_TIMEOUT_MS, UPLOAD_TIMEOUT_MS } from "$lib/api/timeouts";
import { locale, t } from "$lib/i18n";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly detail: unknown,
    /** Seconds from a Retry-After header, when the server sent one. */
    readonly retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/**
 * The server did not answer in time. Deliberately not an ApiError: the request
 * may still have reached the server, so callers treat it like a lost connection
 * and retry rather than as a rejection.
 */
export class ApiTimeoutError extends Error {
  constructor(readonly timeoutMs: number) {
    super(
      t("Pandary did not answer in time. Check the connection and try again."),
    );
    this.name = "ApiTimeoutError";
  }
}

function retryAfterSeconds(value: string | null): number | null {
  if (value === null || !/^\d+$/.test(value.trim())) return null;
  return Number.parseInt(value.trim(), 10);
}

export interface ApiRequest extends Omit<RequestInit, "body"> {
  body?: BodyInit | null;
  json?: unknown;
  /** Milliseconds before the request is abandoned; defaults by request kind. */
  timeoutMs?: number;
}

function cookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${encodeURIComponent(name)}=`;
  for (const part of document.cookie.split(";")) {
    const value = part.trim();
    if (value.startsWith(prefix))
      return decodeURIComponent(value.slice(prefix.length));
  }
  return null;
}

function errorMessage(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && "detail" in detail) {
    const nested = (detail as { detail: unknown }).detail;
    if (typeof nested === "string") return nested;
    if (Array.isArray(nested)) {
      return nested
        .map((entry) =>
          entry && typeof entry === "object" && "msg" in entry
            ? String((entry as { msg: unknown }).msg)
            : String(entry),
        )
        .join("; ");
    }
    if (nested && typeof nested === "object" && "code" in nested) {
      const conflict = nested as {
        code: unknown;
        message?: unknown;
        expected_version?: unknown;
        current_version?: unknown;
        records?: unknown;
      };
      if (conflict.code === "version_conflict") {
        if (Array.isArray(conflict.records)) {
          return t(
            "One or more records changed on another client. Reloaded data must be reviewed before trying the operation again.",
          );
        }
        return t(
          "This record changed on another client (current version {currentVersion}). Reloaded data must be reviewed before saving again.",
          { currentVersion: String(conflict.current_version) },
        );
      }
      if (conflict.code === "invalid_sync_cursor") {
        return t(
          "The saved synchronization position is no longer valid; a fresh synchronization is required.",
        );
      }
      if (typeof conflict.message === "string") return conflict.message;
    }
  }
  return t("Pandary returned {status, number}", { status });
}

export async function api<T>(
  path: string,
  options: ApiRequest = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  // The server translates what it refuses, and why.
  headers.set("Accept-Language", locale());
  let body = options.body;
  if (options.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(options.json);
  }
  const requestPath = path.startsWith("/api/") ? path : `/api/v1${path}`;
  const csrf = cookie("pandary_csrf");
  const method = (options.method ?? "GET").toUpperCase();
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  const { timeoutMs: requestedTimeout, ...init } = options;
  const timeoutMs =
    requestedTimeout ??
    (options.body !== undefined && options.body !== null
      ? UPLOAD_TIMEOUT_MS
      : DEFAULT_TIMEOUT_MS);
  const timeout = AbortSignal.timeout(timeoutMs);
  try {
    const response = await fetch(requestPath, {
      ...init,
      method,
      headers,
      body,
      credentials: "same-origin",
      signal: options.signal
        ? AbortSignal.any([options.signal, timeout])
        : timeout,
    });
    const result = await readResponse<T>(response, requestPath, csrf);
    settleWrite(method, requestPath);
    return result;
  } catch (error) {
    // The deadline covers reading the body too. A caller's own abort, and every
    // answer the server did give, pass through unchanged.
    settleWrite(method, requestPath);
    if (
      !(error instanceof ApiError) &&
      timeout.aborted &&
      !options.signal?.aborted
    )
      throw new ApiTimeoutError(timeoutMs);
    throw error;
  }
}

/**
 * Announces every request that could change server state once it settles,
 * whether it succeeded, failed or timed out, with its full API path.
 */
const WRITE_SETTLED_EVENT = "pandary:write-settled";

function settleWrite(method: string, path: string): void {
  if (["GET", "HEAD", "OPTIONS"].includes(method)) return;
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent(WRITE_SETTLED_EVENT, { detail: path }));
}

async function readResponse<T>(
  response: Response,
  requestPath: string,
  csrf: string | null,
): Promise<T> {
  if (!response.ok) {
    let detail: unknown;
    const raw = await response.text();
    try {
      detail = raw ? JSON.parse(raw) : null;
    } catch {
      detail = raw;
    }
    // A replaced browser session must not be invalidated by an older request.
    if (
      response.status === 401 &&
      !requestPath.startsWith("/api/v1/auth/") &&
      csrf === cookie("pandary_csrf")
    ) {
      window.dispatchEvent(new CustomEvent("pandary:unauthorized"));
    }
    throw new ApiError(
      errorMessage(detail, response.status),
      response.status,
      detail,
      retryAfterSeconds(response.headers.get("Retry-After")),
    );
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/**
 * The URL of one rendition of a media asset. There is no default: a phone original
 * is several megabytes, so small views ask for "thumbnail" (480 px) and large ones
 * for "preview"; "original" is for downloads, crops and opening the file itself.
 */
export function mediaUrl(
  mediaId: string,
  variant: "original" | "preview" | "thumbnail" | "model",
): string {
  const path = `/api/v1/media/assets/${encodeURIComponent(mediaId)}`;
  return variant === "original" ? path : `${path}?variant=${variant}`;
}
