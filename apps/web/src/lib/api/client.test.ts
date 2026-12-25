import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, ApiTimeoutError } from "./client";
import { DEFAULT_TIMEOUT_MS, UPLOAD_TIMEOUT_MS } from "./timeouts";

afterEach(() => vi.unstubAllGlobals());

function failedResponse(detail: unknown, status = 409): Response {
  return new Response(JSON.stringify({ detail }), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("API conflict messages", () => {
  it("turns a version conflict into actionable reload guidance", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        failedResponse({
          code: "version_conflict",
          expected_version: 3,
          current_version: 4,
        }),
      ),
    );

    await expect(api("/nodes/example")).rejects.toMatchObject({
      status: 409,
      message:
        "This record changed on another client (current version 4). Reloaded data must be reviewed before saving again.",
    });
  });

  it("explains an atomic multi-record version conflict", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        failedResponse({
          code: "version_conflict",
          records: [
            {
              node_id: "source",
              expected_version: 3,
              current_version: 4,
            },
          ],
        }),
      ),
    );

    await expect(api("/nodes/target/merge")).rejects.toMatchObject({
      status: 409,
      message:
        "One or more records changed on another client. Reloaded data must be reviewed before trying the operation again.",
    });
  });

  it("explains that an invalid opaque cursor requires fresh synchronization", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => failedResponse({ code: "invalid_sync_cursor" }, 400)),
    );

    await expect(
      api("/sync/changes?after_cursor=unknown"),
    ).rejects.toMatchObject({
      status: 400,
      message:
        "The saved synchronization position is no longer valid; a fresh synchronization is required.",
    });
  });
});

describe("API unauthorized events", () => {
  function browserSession(csrf = "session-a") {
    const document = { cookie: `pandary_csrf=${csrf}` };
    const dispatchEvent = vi.fn();
    vi.stubGlobal("document", document);
    vi.stubGlobal("window", { dispatchEvent });
    return { document, dispatchEvent };
  }

  it("does not invalidate a replacement session for an older request's 401", async () => {
    const browser = browserSession();
    let respond!: (response: Response) => void;
    vi.stubGlobal(
      "fetch",
      vi.fn(() => new Promise<Response>((resolve) => (respond = resolve))),
    );
    const request = api("/nodes/old-workspace").catch(
      (error: unknown) => error,
    );
    browser.document.cookie = "pandary_csrf=session-b";
    respond(failedResponse("Session expired", 401));

    expect(await request).toMatchObject({ status: 401 });
    expect(browser.dispatchEvent).not.toHaveBeenCalled();
  });

  it("still invalidates the current session on a current non-auth 401", async () => {
    const browser = browserSession();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => failedResponse("Session expired", 401)),
    );

    await expect(api("/nodes/current-workspace")).rejects.toMatchObject({
      status: 401,
    });
    expect(browser.dispatchEvent).toHaveBeenCalledOnce();
    expect(browser.dispatchEvent.mock.calls[0][0].type).toBe(
      "pandary:unauthorized",
    );
  });

  it.each(["/auth/login", "/api/v1/auth/login"])(
    "leaves auth failure handling to its caller for %s",
    async (path) => {
      const browser = browserSession();
      vi.stubGlobal(
        "fetch",
        vi.fn(async () => failedResponse("Wrong password", 401)),
      );

      await expect(api(path)).rejects.toMatchObject({ status: 401 });
      expect(browser.dispatchEvent).not.toHaveBeenCalled();
    },
  );
});

describe("API deadlines", () => {
  /** A fetch that never answers, failing only when its signal aborts. */
  function stalledFetch() {
    return vi.fn(
      (_path: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () =>
            reject(init.signal?.reason),
          );
        }),
    );
  }

  it("abandons a stalled request as a retryable timeout, not a server answer", async () => {
    vi.stubGlobal("fetch", stalledFetch());
    const request = api("/nodes/example", { timeoutMs: 20 });
    await expect(request).rejects.toBeInstanceOf(ApiTimeoutError);
    await expect(request).rejects.not.toBeInstanceOf(ApiError);
  });

  it("gives a request with a file body the longer upload deadline", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    const timeout = vi.spyOn(AbortSignal, "timeout");
    await api("/media/uploads/u", { method: "PUT", body: new Blob(["x"]) });
    await api("/nodes/example");
    expect(timeout.mock.calls).toEqual([
      [UPLOAD_TIMEOUT_MS],
      [DEFAULT_TIMEOUT_MS],
    ]);
    timeout.mockRestore();
  });

  it("keeps the caller's own abort rather than reporting a timeout", async () => {
    vi.stubGlobal("fetch", stalledFetch());
    const controller = new AbortController();
    const request = api("/nodes/example", { signal: controller.signal });
    controller.abort(new DOMException("left the page", "AbortError"));
    await expect(request).rejects.toMatchObject({ name: "AbortError" });
  });
});
