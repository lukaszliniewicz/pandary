// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  canRestore,
  isRestoredReceipt,
  restorePacketFor,
  type DeletedItem,
} from "$lib/trash";
import Trash from "./+page.svelte";

const {
  apiMock,
  erasureMock,
  gotoMock,
  notifyMock,
  uuidMock,
  auth,
  setSession,
  resetAuth,
  ApiErrorMock,
} = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    constructor(
      message: string,
      readonly status: number,
      readonly detail?: unknown,
    ) {
      super(message);
    }
  }
  const listeners = new Set<(value: unknown) => void>();
  let state = {
    status: "authenticated",
    session: {
      account_id: "a",
      workspace_id: "w",
      session_id: "s",
      device_id: null,
      role: "member",
    },
  };
  return {
    apiMock: vi.fn(),
    erasureMock: vi.fn(),
    gotoMock: vi.fn(),
    notifyMock: vi.fn(),
    uuidMock: vi.fn(),
    ApiErrorMock,
    auth: {
      subscribe: (listener: (value: unknown) => void) => {
        listeners.add(listener);
        listener(state);
        return () => listeners.delete(listener);
      },
    },
    setSession: (values: Partial<typeof state.session>) => {
      state = { ...state, session: { ...state.session, ...values } };
      for (const listener of listeners) listener(state);
    },
    resetAuth: () => {
      listeners.clear();
      state = {
        status: "authenticated",
        session: {
          account_id: "a",
          workspace_id: "w",
          session_id: "s",
          device_id: null,
          role: "member",
        },
      };
    },
  };
});
// The scenarios below return Trash as a bare row list; the client sees it as the
// single-page envelope the server sends.
vi.mock("$lib/api/client", () => ({
  api: async (...args: [path: string, options?: unknown]) => {
    const [path] = args;
    if (path.startsWith("/trash/")) return erasureMock(...args) as unknown;
    const result: unknown = await apiMock(...args);
    return path.startsWith("/nodes/deleted") && Array.isArray(result)
      ? {
          items: result,
          total: result.length,
          next_cursor: null,
          has_more: false,
        }
      : result;
  },
  ApiError: ApiErrorMock,
}));
vi.mock("$lib/stores/auth", () => ({ authState: auth }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/browserCrypto", () => ({ newUuid: uuidMock }));
vi.mock("$app/navigation", () => ({ goto: gotoMock }));
vi.mock("$app/paths", () => ({
  resolve: (path: string, params?: { id: string }) =>
    path.replace("[id]", params?.id ?? ""),
}));

function item(overrides: Partial<DeletedItem> = {}): DeletedItem {
  return {
    node_id: "node-one",
    display_name: "Red toolbox",
    version: 2,
    deleted_at: "2026-10-05T10:00:00Z",
    purge_after: "2099-10-06T12:00:00Z",
    ...overrides,
  };
}
function receipt(version = 2, nodeId = "node-one") {
  return {
    tombstone_id: "tombstone-one",
    node_id: nodeId,
    state: "restored",
    deleted_at: "2026-10-05T10:00:00Z",
    deletion_version: version,
    purge_after: "2099-10-06T12:00:00Z",
    restored_at: "2026-10-06T12:00:00Z",
    restoration_version: version + 1,
  };
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((ok, no) => {
    resolve = ok;
    reject = no;
  });
  return { promise, resolve, reject };
}
function posts() {
  return apiMock.mock.calls.filter(([, options]) => options?.method === "POST");
}
async function ready() {
  const button = await screen.findByRole("button", {
    name: "Restore",
  });
  await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
  return button;
}
async function refresh() {
  await fireEvent.click(screen.getByRole("button", { name: "Refresh Trash" }));
}
async function settle() {
  await tick();
  await Promise.resolve();
  await tick();
}

beforeEach(() => {
  resetAuth();
  apiMock.mockReset();
  erasureMock.mockReset();
  erasureMock.mockImplementation((path: string) =>
    Promise.resolve(
      path === "/trash/settings" ? { auto_empty: false, grace_days: 30 } : null,
    ),
  );
  gotoMock.mockReset().mockResolvedValue(undefined);
  notifyMock.mockReset();
  uuidMock.mockReset().mockReturnValue("operation-one");
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("Trash restore authority and recovery", () => {
  it("freezes restore identity and validates expiry and a matching receipt", () => {
    const source = item();
    const packet = restorePacketFor(source, "operation-one");
    source.version = 99;
    expect(Object.isFrozen(packet)).toBe(true);
    expect(packet.expectedVersion).toBe(2);
    expect(canRestore(source, Date.parse(source.purge_after) - 1)).toBe(true);
    expect(canRestore(source, Date.parse(source.purge_after))).toBe(false);
    expect(canRestore(item({ purge_after: "invalid" }), Date.now())).toBe(
      false,
    );
    expect(isRestoredReceipt(receipt(), packet)).toBe(true);
    for (const invalid of [
      null,
      {},
      receipt(3),
      receipt(2, "another-node"),
      { ...receipt(), state: "active" },
      { ...receipt(), restored_at: null },
      { ...receipt(), purge_after: "invalid" },
    ])
      expect(isRestoredReceipt(invalid, packet)).toBe(false);
  });

  it("allows a member to restore and resolves navigation after current readback", async () => {
    let restored = false;
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) => {
        if (options?.method === "POST") {
          restored = true;
          return receipt();
        }
        return restored ? [] : [item()];
      },
    );
    render(Trash);
    await fireEvent.click(await ready());
    await waitFor(() =>
      expect(gotoMock).toHaveBeenCalledWith("/catalogue/node-one"),
    );
    expect(posts()).toHaveLength(1);
    expect(notifyMock).toHaveBeenCalledWith("Item restored.", "positive");
    expect(screen.getByRole("heading", { name: "Trash" })).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Find" }).getAttribute("href"),
    ).toBe("/catalogue");
  });

  it("locks every restore and refresh while a frozen request is pending", async () => {
    const held = deferred<unknown>();
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method === "POST"
        ? held.promise
        : Promise.resolve([
            item(),
            item({ node_id: "node-two", display_name: "Blue case" }),
          ]),
    );
    render(Trash);
    const buttons = await screen.findAllByRole("button", {
      name: "Restore",
    });
    await waitFor(() =>
      expect(buttons[0].hasAttribute("disabled")).toBe(false),
    );
    await fireEvent.click(buttons[0]);
    await fireEvent.click(buttons[1]);
    await refresh();
    expect(posts()).toHaveLength(1);
    expect(apiMock).toHaveBeenCalledTimes(2);
    expect(buttons.every((button) => button.hasAttribute("disabled"))).toBe(
      true,
    );
    expect(posts()[0]).toEqual([
      "/nodes/node-one/restore-deleted?expected_version=2",
      { method: "POST", headers: { "Idempotency-Key": "operation-one" } },
    ]);
    held.reject(new Error("lost response"));
    await screen.findByRole("button", { name: "Retry same restore" });
  });

  for (const failure of [408, 503, "network"] as const) {
    it(`retries the exact ${failure} intent despite a missing row, then preserves a later deletion`, async () => {
      let writes = 0;
      let rows = [item()];
      apiMock.mockImplementation(
        async (_path: string, options?: { method?: string }) => {
          if (options?.method !== "POST") return rows;
          writes += 1;
          if (writes === 1) {
            rows = [];
            throw failure === "network"
              ? new Error("lost response")
              : new ApiErrorMock("unavailable", failure);
          }
          if (writes === 2) {
            rows = [item({ version: 4 })];
            return receipt();
          }
          rows = [];
          return receipt(4);
        },
      );
      uuidMock
        .mockReturnValueOnce("operation-one")
        .mockReturnValue("operation-two");
      render(Trash);
      await fireEvent.click(await ready());
      const retry = await screen.findByRole("button", {
        name: "Retry same restore",
      });
      await refresh();
      await screen.findByRole("heading", { name: "No deleted items" });
      expect(
        screen
          .getByRole("button", { name: "Finish restore review" })
          .hasAttribute("disabled"),
      ).toBe(true);
      expect(posts()).toHaveLength(1);
      expect(gotoMock).not.toHaveBeenCalled();
      await fireEvent.click(retry);
      await screen.findByText(
        "The earlier restore is confirmed, but this item is in Trash again. Review its current recovery period before starting a new restore.",
      );
      expect(posts()[1]).toEqual(posts()[0]);
      expect(uuidMock).toHaveBeenCalledTimes(1);
      expect(gotoMock).not.toHaveBeenCalled();
      expect(
        screen
          .getByRole("button", { name: "Restore" })
          .hasAttribute("disabled"),
      ).toBe(true);
      await fireEvent.click(
        screen.getByRole("button", { name: "Finish restore review" }),
      );
      await fireEvent.click(await ready());
      await waitFor(() => expect(gotoMock).toHaveBeenCalledTimes(1));
      expect(posts()[2]).toEqual([
        "/nodes/node-one/restore-deleted?expected_version=4",
        { method: "POST", headers: { "Idempotency-Key": "operation-two" } },
      ]);
    });
  }

  it("keeps a malformed success response uncertain", async () => {
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) =>
        options?.method === "POST" ? receipt(2, "wrong-node") : [item()],
    );
    render(Trash);
    await fireEvent.click(await ready());
    await screen.findByRole("button", { name: "Retry same restore" });
    expect(gotoMock).not.toHaveBeenCalled();
    expect(notifyMock).not.toHaveBeenCalled();
  });

  it("requires a fresh read and explicit review after409 without replaying", async () => {
    let rows = [item()];
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) => {
        if (options?.method === "POST") {
          rows = [item({ version: 4 })];
          throw new ApiErrorMock("Current version changed", 409);
        }
        return rows;
      },
    );
    render(Trash);
    await fireEvent.click(await ready());
    await screen.findByText("Current version changed");
    expect(
      screen.queryByRole("button", { name: "Retry same restore" }),
    ).toBeNull();
    const review = screen.getByRole("button", {
      name: "Finish restore review",
    });
    expect(review.hasAttribute("disabled")).toBe(true);
    await refresh();
    await waitFor(() => expect(review.hasAttribute("disabled")).toBe(false));
    expect(posts()).toHaveLength(1);
    await fireEvent.click(review);
    await ready();
  });

  it("a rejected replay cannot prove the earlier uncertain restore failed", async () => {
    let writes = 0;
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) => {
        if (options?.method === "POST") {
          writes += 1;
          if (writes === 1) throw new Error("lost response");
          throw new ApiErrorMock("Grace period expired", 409);
        }
        return [item()];
      },
    );
    render(Trash);
    await fireEvent.click(await ready());
    await fireEvent.click(
      await screen.findByRole("button", { name: "Retry same restore" }),
    );
    await screen.findByText("Grace period expired");
    await refresh();
    await settle();
    expect(
      screen
        .getByRole("button", { name: "Finish restore review" })
        .hasAttribute("disabled"),
    ).toBe(true);
    await fireEvent.click(
      screen.getByRole("button", { name: "Stop local recovery" }),
    );
    await screen.findByText(
      "Local recovery stopped. This did not undo or confirm the earlier restore. Refresh and review Trash before another restore.",
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Finish restore review" }),
    );
    await ready();
    expect(posts()).toHaveLength(2);
    expect(posts()[1]).toEqual(posts()[0]);
  });

  it("separates a confirmed restore from a failed read and recovers by GET only", async () => {
    let writes = 0;
    let reads = 0;
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) => {
        if (options?.method === "POST") {
          writes += 1;
          return receipt();
        }
        reads += 1;
        if (reads === 1) return [item()];
        if (reads === 2) throw new ApiErrorMock("Trash unavailable", 503);
        return [];
      },
    );
    render(Trash);
    await fireEvent.click(await ready());
    await screen.findByText(
      "The item was restored, but Trash could not be refreshed. Refresh Trash to load current results.",
    );
    expect(
      screen.queryByRole("button", { name: "Retry same restore" }),
    ).toBeNull();
    expect(gotoMock).not.toHaveBeenCalled();
    await refresh();
    await waitFor(() => expect(gotoMock).toHaveBeenCalledTimes(1));
    expect(writes).toBe(1);
  });

  it("offers navigation recovery without repeating the confirmed restore", async () => {
    let restored = false;
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) => {
        if (options?.method === "POST") {
          restored = true;
          return receipt();
        }
        return restored ? [] : [item()];
      },
    );
    gotoMock
      .mockRejectedValueOnce(new Error("navigation failed"))
      .mockResolvedValue(undefined);
    render(Trash);
    await fireEvent.click(await ready());
    const open = await screen.findByRole("button", {
      name: "Open restored item",
    });
    await waitFor(() => expect(open.hasAttribute("disabled")).toBe(false));
    await fireEvent.click(open);
    await waitFor(() => expect(gotoMock).toHaveBeenCalledTimes(2));
    expect(posts()).toHaveLength(1);
  });

  it("loads the next page of Trash on request", async () => {
    apiMock.mockImplementation((path: string) =>
      Promise.resolve(
        path.includes("cursor=")
          ? {
              items: [
                item({ node_id: "n2", display_name: "Second page item" }),
              ],
              total: 2,
              next_cursor: null,
              has_more: false,
            }
          : {
              items: [item()],
              total: 2,
              next_cursor: "page two",
              has_more: true,
            },
      ),
    );
    render(Trash);
    expect(await screen.findByText("Showing 1 of 2")).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Second page item")).toBeTruthy();
    expect(apiMock).toHaveBeenLastCalledWith(
      "/nodes/deleted?cursor=page%20two",
    );
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("retains useful rows but blocks writes after a failed list refresh", async () => {
    let reads = 0;
    apiMock.mockImplementation(async () => {
      reads += 1;
      if (reads === 2) throw new Error("Read failed");
      return [item()];
    });
    render(Trash);
    await ready();
    await refresh();
    await screen.findByText("Read failed");
    expect(screen.getByRole("heading", { name: "Red toolbox" })).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    expect(posts()).toHaveLength(0);
    await refresh();
    await ready();
    expect(reads).toBe(3);
  });

  it("rechecks the actual deadline at click even before its minute timer fires", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-10-06T12:00:00Z"));
    apiMock.mockResolvedValue([item({ purge_after: "2026-10-06T12:00:01Z" })]);
    render(Trash);
    await settle();
    const button = screen.getByRole("button", { name: "Restore" });
    vi.setSystemTime(new Date("2026-10-06T12:00:02Z"));
    await fireEvent.click(button);
    expect(posts()).toHaveLength(0);
    expect(screen.getByText("Recovery period ended")).toBeTruthy();
  });

  it("updates expiry without network polling and cancels its timer", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-10-06T12:00:00Z"));
    apiMock.mockResolvedValue([item({ purge_after: "2026-10-06T12:00:01Z" })]);
    const mounted = render(Trash);
    await settle();
    expect(vi.getTimerCount()).toBe(1);
    await vi.advanceTimersByTimeAsync(60_000);
    await settle();
    expect(screen.getByText("Recovery period ended")).toBeTruthy();
    expect(apiMock).toHaveBeenCalledTimes(1);
    mounted.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  for (const rejected of [false, true]) {
    it(`ignores a replaced-session read ${rejected ? "rejection" : "result"}`, async () => {
      const old = deferred<DeletedItem[]>();
      let reads = 0;
      apiMock.mockImplementation(() =>
        ++reads === 1
          ? old.promise
          : Promise.resolve([item({ display_name: "New session item" })]),
      );
      render(Trash);
      await settle();
      setSession({ role: "owner", session_id: "new-session" });
      await screen.findByRole("heading", { name: "New session item" });
      if (rejected) old.reject(new Error("Old read failed"));
      else old.resolve([item({ display_name: "Old session item" })]);
      await settle();
      expect(screen.queryByText("Old read failed")).toBeNull();
      expect(screen.queryByText("Old session item")).toBeNull();
      expect(
        screen.getByRole("heading", { name: "New session item" }),
      ).toBeTruthy();
    });

    it(`an old-session write ${rejected ? "rejection" : "result"} cannot unlock the new-session write`, async () => {
      const old = deferred<unknown>();
      const fresh = deferred<unknown>();
      let writes = 0;
      apiMock.mockImplementation(
        (_path: string, options?: { method?: string }) =>
          options?.method === "POST"
            ? ++writes === 1
              ? old.promise
              : fresh.promise
            : Promise.resolve([item()]),
      );
      render(Trash);
      await fireEvent.click(await ready());
      setSession({ session_id: "new-session" });
      await settle();
      await fireEvent.click(await ready());
      if (rejected) old.reject(new Error("Old write failed"));
      else old.resolve(receipt());
      await settle();
      expect(notifyMock).not.toHaveBeenCalled();
      expect(gotoMock).not.toHaveBeenCalled();
      expect(
        screen
          .getByRole("button", { name: "Restore" })
          .hasAttribute("disabled"),
      ).toBe(true);
      fresh.reject(new Error("New response lost"));
      await screen.findByRole("button", { name: "Retry same restore" });
    });

    for (const kind of ["read", "write"] as const) {
      it(`ignores an unmounted ${kind} ${rejected ? "rejection" : "result"}`, async () => {
        const held = deferred<unknown>();
        apiMock.mockImplementation(
          (_path: string, options?: { method?: string }) =>
            (kind === "write" ? options?.method === "POST" : !options)
              ? held.promise
              : Promise.resolve([item()]),
        );
        const mounted = render(Trash);
        if (kind === "write") await fireEvent.click(await ready());
        else await settle();
        mounted.unmount();
        if (rejected) held.reject(new Error("Closed page failed"));
        else held.resolve(kind === "write" ? receipt() : [item()]);
        await settle();
        expect(notifyMock).not.toHaveBeenCalled();
        expect(gotoMock).not.toHaveBeenCalled();
      });
    }
  }
});

describe("deleting for good", () => {
  const preview = {
    records: 1,
    photos: 3,
    notes: 1,
    documents: 0,
    bytes: 2_500_000,
    kept_shared: 1,
    blocked: 0,
    digest: "first",
  };
  let answers: Record<string, (json: unknown) => Promise<unknown>>;

  function sent(path: string): unknown[] {
    return erasureMock.mock.calls
      .filter(([called, options]) => called === path && options)
      .map(([, options]) => (options as { json: unknown }).json);
  }

  beforeEach(() => {
    apiMock.mockResolvedValue([item()]);
    answers = {
      "/trash/settings": (json) =>
        Promise.resolve({ auto_empty: false, grace_days: 30, ...(json ?? {}) }),
      "/trash/erasures/current": () => Promise.resolve(null),
      "/trash/erasure-preview": () => Promise.resolve(preview),
      "/trash/erasures": () => Promise.resolve({ records: 1 }),
    };
    erasureMock.mockImplementation(
      (path: string, options?: { json?: unknown }) =>
        answers[path]?.(options?.json),
    );
  });

  it("is not offered to members", async () => {
    render(Trash);
    await ready();
    expect(screen.queryByRole("button", { name: /permanently/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Empty Trash" })).toBeNull();
    expect(await screen.findByText(/An administrator can delete/)).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("shows what goes with a record and deletes exactly that", async () => {
    setSession({ role: "admin" });
    render(Trash);
    await ready();
    await fireEvent.click(
      screen.getByRole("button", { name: "Delete Red toolbox permanently" }),
    );
    expect(await screen.findByText(/3 photos and 1 note/)).toBeTruthy();
    expect(screen.getByText(/2.5 MB/)).toBeTruthy();
    expect(screen.getByText(/another record uses it/)).toBeTruthy();
    expect(sent("/trash/erasures")).toEqual([]);

    apiMock.mockResolvedValue([]);
    await fireEvent.click(
      screen.getByRole("button", { name: "Delete permanently" }),
    );
    expect(await screen.findByText("No deleted items")).toBeTruthy();
    expect(sent("/trash/erasures")).toEqual([
      { node_ids: ["node-one"], digest: "first" },
    ]);
  });

  it("says which records stay because something is still inside", async () => {
    setSession({ role: "admin" });
    answers["/trash/erasure-preview"] = () =>
      Promise.resolve({ ...preview, records: 4, blocked: 1 });
    render(Trash);
    await ready();
    await fireEvent.click(screen.getByRole("button", { name: "Empty Trash" }));
    expect(
      await screen.findByText(/1 record\s+stays in Trash.*inside it/s),
    ).toBeTruthy();
    expect(screen.getByText(/This deletes 4 records/)).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    answers["/trash/erasure-preview"] = () =>
      Promise.resolve({
        ...preview,
        records: 0,
        photos: 0,
        notes: 0,
        bytes: 0,
        kept_shared: 0,
        blocked: 2,
      });
    await fireEvent.click(screen.getByRole("button", { name: "Empty Trash" }));
    expect(
      await screen.findByText(/2 records\s+stay in Trash.*inside them/s),
    ).toBeTruthy();
    expect(screen.queryByText(/This deletes/)).toBeNull();
    expect(screen.queryByText(/cannot be undone/)).toBeNull();
    expect(
      screen
        .getByRole("button", { name: "Delete permanently" })
        .hasAttribute("disabled"),
    ).toBe(true);
  });

  it("asks again when the preview no longer fits", async () => {
    setSession({ role: "owner" });
    answers["/trash/erasures"] = () => {
      answers["/trash/erasure-preview"] = () =>
        Promise.resolve({ ...preview, photos: 4, digest: "second" });
      return Promise.reject(
        new ApiErrorMock("Changed", 409, {
          detail: { code: "erasure_preview_changed" },
        }),
      );
    };
    render(Trash);
    await ready();
    await fireEvent.click(
      screen.getByRole("button", { name: "Delete Red toolbox permanently" }),
    );
    await screen.findByText(/3 photos/);
    await fireEvent.click(
      screen.getByRole("button", { name: "Delete permanently" }),
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "check again",
    );
    expect(screen.getByText(/4 photos/)).toBeTruthy();
    answers["/trash/erasures"] = () => Promise.resolve({ records: 1 });
    await fireEvent.click(
      screen.getByRole("button", { name: "Delete permanently" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sent("/trash/erasures").at(-1)).toEqual({
      node_ids: ["node-one"],
      digest: "second",
    });
  });

  it("follows the emptying of the whole Trash to its end", async () => {
    setSession({ role: "owner" });
    render(Trash);
    await ready();
    await fireEvent.click(screen.getByRole("button", { name: "Empty Trash" }));
    vi.useFakeTimers();
    await vi.waitFor(() => screen.getByText(/1 record with 3 photos/));
    let done = 40;
    answers["/trash/erasures/current"] = () =>
      Promise.resolve(
        done < 120 ? { state: "running", done, total: 120 } : null,
      );
    await fireEvent.click(
      screen.getByRole("button", { name: "Delete 1 record permanently" }),
    );
    await vi.waitFor(() => screen.getByText(/40\s+of 120 records/));
    expect(sent("/trash/erasures")).toEqual([{ all: true, digest: "first" }]);
    expect(
      screen
        .getByRole("button", { name: "Empty Trash" })
        .hasAttribute("disabled"),
    ).toBe(true);
    done = 120;
    apiMock.mockResolvedValue([]);
    await vi.advanceTimersByTimeAsync(2_000);
    await vi.waitFor(() => screen.getByText("No deleted items"));
    expect(screen.queryByText(/of 120 records/)).toBeNull();
  });

  it("empties automatically only after somebody turns it on", async () => {
    setSession({ role: "admin" });
    render(Trash);
    const box = await screen.findByRole<HTMLInputElement>("checkbox");
    expect(box.checked).toBe(false);
    await fireEvent.click(box);
    await waitFor(() =>
      expect(sent("/trash/settings")).toEqual([{ auto_empty: true }]),
    );
    expect(box.checked).toBe(true);

    answers["/trash/settings"] = () => Promise.reject(new Error("Offline"));
    await fireEvent.click(box);
    await waitFor(() => expect(box.checked).toBe(true));
  });
});
