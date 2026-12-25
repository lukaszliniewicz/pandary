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
  activityActionFor,
  isActivityReceipt,
  activityLogEntries,
  activityLogComponents,
  filterActivityLogs,
  jobCounts,
  jobIdentity,
} from "$lib/activity";
import type { Job, ActivityEvent, OperationalLogEntry } from "$lib/api/types";
import Activity from "./+page.svelte";

const {
  apiMock,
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
      device_id: null as string | null,
      role: "member",
    },
  };
  return {
    apiMock: vi.fn(),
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
          device_id: null as string | null,
          role: "member",
        },
      };
    },
  };
});
// The scenarios return the job ledger as one bare page and do not script the summary
// cards; the client sees the server's envelope and a quiet summary.
vi.mock("$lib/api/client", () => ({
  api: async (...args: [path: string, options?: unknown]) => {
    const [path] = args;
    if (path === "/jobs/summary")
      return {
        active: 0,
        waiting_external: 0,
        oldest_waiting_external_at: null,
        failed: 0,
        waiting_external_profiles: [],
      };
    const result: unknown = await apiMock(...args);
    if (
      path.startsWith("/jobs?") &&
      result !== null &&
      typeof result === "object" &&
      "jobs" in result &&
      Array.isArray(result.jobs) &&
      !("next_cursor" in result)
    )
      return {
        ...result,
        total: result.jobs.length,
        next_cursor: null,
        has_more: false,
      };
    return result;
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

function job(overrides: Partial<Job> = {}): Job {
  return {
    id: "run-one",
    record_type: "processing_run",
    kind: "processing.object",
    state: "failed_permanent",
    priority: 100,
    subject_type: "node",
    subject_id: "node-one",
    created_at: "2026-10-06T12:00:00Z",
    available_at: null,
    failure_code: "provider_failed",
    failure_detail: "Provider failed",
    stage_count: 1,
    latency_ms: null,
    estimated_cost: null,
    cost_currency: null,
    delivery_attempts: null,
    retry_generation: null,
    current_delivery_attempt_id: null,
    retryable: true,
    retry_guidance: null,
    ...overrides,
  };
}
function receipt(id = "run-one", generation = 1) {
  return {
    id,
    state: "runnable",
    input_manifest: { retry_generation: generation },
    retry_idempotency_supported: true,
  };
}
function deliveryReceipt(id = "event-one", generation = 1) {
  return {
    id,
    record_type: "outbox_event",
    state: "pending",
    retry_generation: generation,
  };
}
function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (reason: unknown) => void;
  const promise = new Promise<T>((ok, no) => {
    resolve = ok;
    reject = no;
  });
  return { promise, resolve, reject };
}
function posts() {
  return apiMock.mock.calls.filter(([, options]) => options?.method === "POST");
}
function mockLedger(
  rows: () => Job[],
  post: (path: string, options: unknown) => unknown = () => receipt(),
  logs: () => unknown = () => ({ entries: [] }),
) {
  apiMock.mockImplementation(
    async (path: string, options?: { method?: string }) => {
      if (options?.method === "POST") return post(path, options);
      if (path === "/jobs?limit=200") return { jobs: rows() };
      if (path === "/activity?limit=200") return { events: [] };
      if (path === "/diagnostics/logs?limit=200") return logs();
      if (path.endsWith("/attempts")) return { attempts: [] };
      throw new Error(`Unexpected API request ${path}`);
    },
  );
}
async function ready() {
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Retry" }).hasAttribute("disabled"),
    ).toBe(false),
  );
  return screen.getByRole("button", { name: "Retry" });
}
async function settle() {
  for (let i = 0; i < 5; i++) {
    await Promise.resolve();
    await tick();
  }
}
async function refresh() {
  const button = screen.getByRole("button", { name: "Refresh" });
  await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
  await fireEvent.click(button);
  await settle();
}
beforeEach(() => {
  resetAuth();
  apiMock.mockReset();
  notifyMock.mockReset();
  gotoMock.mockReset();
  uuidMock.mockReset();
  let n = 0;
  uuidMock.mockImplementation(() => `operation-${++n}`);
  window.history.replaceState({}, "", "/activity");
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Activity projections and action identity", () => {
  it("preserves log provenance, filtering/counts and distinct mixed-record identity", () => {
    const run = job(),
      outbox = job({
        record_type: "outbox_event",
        id: run.id,
        state: "retry_wait",
        retry_generation: 0,
      });
    const event: ActivityEvent = {
      id: "audit-one",
      action: "settings.retired",
      subject_type: "policy",
      subject_id: null,
      detail: { message: "Policy retired" },
      occurred_at: "2026-10-06T13:00:00Z",
    };
    const operational: OperationalLogEntry = {
      sequence: 3,
      occurred_at: "2026-10-06T14:00:00Z",
      level: "info",
      component: "api",
      summary: "Request complete",
      detail: { request_id: "long-request-identifier" },
    };
    const logs = activityLogEntries([run, outbox], [event], [operational]);
    expect(logs.map((entry) => entry.id)).toEqual([
      "operational:3",
      "audit:audit-one",
      "job:processing_run:run-one",
      "job:outbox_event:run-one",
    ]);
    expect(logs[0].subject).toBe("request · long-request");
    expect(logs[1].level).toBe("warning");
    expect(
      filterActivityLogs(logs, {
        level: "info",
        component: "api",
        search: " IDENTIFIER ",
      }),
    ).toHaveLength(1);
    expect(activityLogComponents(logs)).toEqual([
      "api",
      "processing",
      "settings",
    ]);
    expect(jobCounts([run, outbox, job({ state: "succeeded" })])).toEqual({
      active: 1,
      failed: 2,
      completed: 1,
    });
    expect(jobIdentity(run)).not.toBe(jobIdentity(outbox));
    const packet = activityActionFor(outbox, "retry", "frozen-op");
    outbox.id = "changed";
    outbox.retry_generation = 8;
    expect(Object.isFrozen(packet)).toBe(true);
    expect(isActivityReceipt(deliveryReceipt("run-one"), packet)).toBe(true);
    expect(isActivityReceipt(deliveryReceipt("changed"), packet)).toBe(false);
    expect(
      isActivityReceipt(receipt(), activityActionFor(run, "retry", "run-op")),
    ).toBe(true);
  });
});
describe("Activity recovery", () => {
  it("opens on runs waiting for an outside agent when linked there", async () => {
    window.history.replaceState({}, "", "/activity?state=waiting_external");
    mockLedger(() => [
      job({
        state: "waiting_external",
        retryable: false,
        profile_name: "Passive processing",
        execution_mode: "passive",
      }),
      job({ id: "run-two", state: "succeeded", retryable: false }),
    ]);
    render(Activity);
    expect(
      await screen.findByText(/“Passive processing” is a passive profile/),
    ).toBeTruthy();
    expect(
      (screen.getByLabelText("Filter job state") as HTMLSelectElement).value,
    ).toBe("waiting_external");
    expect(
      screen.getByText("waiting for an agent", { selector: ".status-pill" }),
    ).toBeTruthy();
    expect(
      screen.queryByText("succeeded", { selector: ".status-pill" }),
    ).toBeNull();
  });
  it("allows members to send a keyed processing retry and read back current state", async () => {
    let accepted = false;
    mockLedger(
      () => [job(accepted ? { state: "runnable", retryable: false } : {})],
      () => {
        accepted = true;
        return receipt();
      },
    );
    render(Activity);
    await fireEvent.click(await ready());
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Retry request accepted.",
        "positive",
      ),
    );
    await settle();
    expect(posts()).toEqual([
      [
        "/processing-runs/run-one/retry",
        { method: "POST", headers: { "Idempotency-Key": "operation-1" } },
      ],
    ]);
    expect(
      screen.getByText("runnable", { selector: ".status-pill" }),
    ).toBeTruthy();
  });
  it("keeps outbox and processing rows with equal UUIDs distinct and attempts outbox-only", async () => {
    const outbox = job({
      id: "run-one",
      record_type: "outbox_event",
      state: "dead_letter",
      retry_generation: 0,
      delivery_attempts: 2,
    });
    mockLedger(
      () => [job(), outbox],
      () => deliveryReceipt("run-one"),
      () => {
        throw new ApiErrorMock("Owner only", 403);
      },
    );
    render(Activity);
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(2),
    );
    const attempts = screen.getByRole("button", { name: "Attempts" });
    await fireEvent.click(attempts);
    await settle();
    expect(apiMock).toHaveBeenCalledWith("/jobs/run-one/attempts");
    await fireEvent.click(screen.getByRole("button", { name: "Logs" }));
    expect(screen.getByText(/requires an administrator/)).toBeTruthy();
  });
  it("holds one global write lock through post-confirmation readback", async () => {
    const write = deferred<unknown>(),
      read = deferred<unknown>();
    let waiting = false;
    mockLedger(
      () => [job(), job({ id: "run-two" })],
      () => {
        waiting = true;
        return write.promise;
      },
    );
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path, options) =>
      waiting && !options && path === "/jobs?limit=200"
        ? read.promise
        : original(path, options),
    );
    render(Activity);
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(2),
    );
    const buttons = screen.getAllByRole("button", { name: "Retry" });
    await fireEvent.click(buttons[0]);
    await fireEvent.click(buttons[1]);
    await fireEvent.click(buttons[0]);
    expect(posts()).toHaveLength(1);
    write.resolve(receipt());
    await settle();
    expect(
      screen.getByRole("button", { name: "Refresh" }).hasAttribute("disabled"),
    ).toBe(true);
    expect(posts()).toHaveLength(1);
    read.resolve({ jobs: [job({ state: "runnable", retryable: false })] });
    await settle();
    expect(
      screen.getByRole("button", { name: "Refresh" }).hasAttribute("disabled"),
    ).toBe(false);
  });
  for (const failure of [408, 503, "network"] as const)
    it(`replays the same processing retry after ${failure} despite a missing row and later failure`, async () => {
      let rows = [job()],
        writes = 0;
      mockLedger(
        () => rows,
        () => {
          writes++;
          if (writes === 1) {
            rows = [];
            throw failure === "network"
              ? new Error("Connection lost")
              : new ApiErrorMock("Lost", failure);
          }
          rows = [job()];
          return receipt();
        },
      );
      render(Activity);
      await fireEvent.click(await ready());
      await screen.findByText(
        "Could not confirm the request. It may already have completed.",
      );
      await refresh();
      expect(
        screen
          .getByRole("button", { name: "Finish action review" })
          .hasAttribute("disabled"),
      ).toBe(true);
      expect(posts()).toHaveLength(1);
      await fireEvent.click(
        screen.getByRole("button", { name: "Retry same request" }),
      );
      await screen.findByText(/The earlier request is confirmed/);
      await settle();
      expect(posts()[1]).toEqual(posts()[0]);
      expect(uuidMock).toHaveBeenCalledTimes(1);
      expect(
        screen.getByRole("button", { name: "Retry" }).hasAttribute("disabled"),
      ).toBe(true);
      await fireEvent.click(
        screen.getByRole("button", { name: "Finish action review" }),
      );
      await fireEvent.click(await ready());
      await settle();
      expect(posts()[2][1].headers["Idempotency-Key"]).toBe("operation-2");
    });
  it("pins an outbox retry generation and repeats its exact key", async () => {
    let rows = [
        job({
          id: "event-one",
          record_type: "outbox_event",
          state: "dead_letter",
          retry_generation: 0,
        }),
      ],
      writes = 0;
    mockLedger(
      () => rows,
      () => {
        writes++;
        if (writes === 1) throw new Error("Lost");
        rows = [
          {
            ...rows[0],
            state: "pending",
            retryable: false,
            retry_generation: 1,
          },
        ];
        return deliveryReceipt();
      },
    );
    render(Activity);
    await fireEvent.click(await ready());
    await screen.findByRole("button", { name: "Retry same request" });
    await fireEvent.click(
      screen.getByRole("button", { name: "Retry same request" }),
    );
    await settle();
    expect(posts()[0][0]).toBe("/jobs/event-one/retry");
    expect(posts()[1]).toEqual(posts()[0]);
    expect(notifyMock).toHaveBeenCalledWith(
      "Retry request accepted.",
      "positive",
    );
  });
  it("treats malformed successful response as unknown, without a success notification", async () => {
    mockLedger(
      () => [job()],
      () => receipt("wrong-run"),
    );
    render(Activity);
    await fireEvent.click(await ready());
    await screen.findByRole("button", { name: "Retry same request" });
    expect(notifyMock).not.toHaveBeenCalled();
  });
  it("requires a fresh read and explicit review after an initial409", async () => {
    mockLedger(
      () => [job()],
      () => {
        throw new ApiErrorMock("Run changed", 409);
      },
    );
    render(Activity);
    await fireEvent.click(await ready());
    await screen.findByText("Run changed");
    expect(
      screen.queryByRole("button", { name: "Retry same request" }),
    ).toBeNull();
    expect(
      screen
        .getByRole("button", { name: "Finish action review" })
        .hasAttribute("disabled"),
    ).toBe(true);
    await refresh();
    await fireEvent.click(
      screen.getByRole("button", { name: "Finish action review" }),
    );
    await ready();
    expect(posts()).toHaveLength(1);
  });
  it("retains prior uncertainty after a replay409 until recovery is explicitly stopped", async () => {
    let writes = 0;
    mockLedger(
      () => [job()],
      () => {
        throw ++writes === 1
          ? new Error("Lost")
          : new ApiErrorMock("Key conflict", 409);
      },
    );
    render(Activity);
    await fireEvent.click(await ready());
    await screen.findByRole("button", { name: "Retry same request" });
    await fireEvent.click(
      screen.getByRole("button", { name: "Retry same request" }),
    );
    await screen.findByText("Key conflict");
    await refresh();
    expect(
      screen
        .getByRole("button", { name: "Finish action review" })
        .hasAttribute("disabled"),
    ).toBe(true);
    await fireEvent.click(
      screen.getByRole("button", { name: "Stop local recovery" }),
    );
    expect(screen.getByText(/did not undo or confirm/)).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Finish action review" }),
    );
    await ready();
    expect(posts()).toHaveLength(2);
  });
  it("recovers a confirmed cancellation with a GET after failed refresh", async () => {
    let accepted = false,
      failRead = true;
    mockLedger(
      () => {
        if (accepted && failRead) {
          failRead = false;
          throw new Error("Ledger unavailable");
        }
        return [
          job({ state: accepted ? "cancelled" : "running", retryable: false }),
        ];
      },
      () => {
        accepted = true;
        return {
          run_id: "run-one",
          state: "requested",
          requested_at: "2026-10-06T12:00:00Z",
        };
      },
    );
    render(Activity);
    const cancel = await screen.findByRole("button", { name: "Cancel" });
    await waitFor(() => expect(cancel.hasAttribute("disabled")).toBe(false));
    await fireEvent.click(cancel);
    await screen.findByText(
      /The request was accepted, but activity could not be refreshed/,
    );
    expect(notifyMock).toHaveBeenCalledWith(
      "Cancellation requested.",
      "positive",
    );
    expect(posts()[0]).toEqual([
      "/processing-runs/run-one/cancel",
      {
        method: "POST",
        json: { reason: "Cancelled from the activity ledger" },
      },
    ]);
    expect(
      screen.queryByRole("button", { name: "Retry same request" }),
    ).toBeNull();
    await refresh();
    expect(posts()).toHaveLength(1);
    expect(
      screen.getByText("cancelled", { selector: ".status-pill" }),
    ).toBeTruthy();
  });
  it("does not repeat or infer an uncertain cancellation from refreshed job state", async () => {
    let rows = [job({ state: "running", retryable: false })];
    mockLedger(
      () => rows,
      () => {
        rows = [];
        throw new Error("Lost");
      },
    );
    render(Activity);
    const cancel = await screen.findByRole("button", { name: "Cancel" });
    await waitFor(() => expect(cancel.hasAttribute("disabled")).toBe(false));
    await fireEvent.click(cancel);
    await screen.findByText(/Could not confirm the request/);
    await refresh();
    expect(
      screen.queryByRole("button", { name: "Retry same request" }),
    ).toBeNull();
    expect(
      screen
        .getByRole("button", { name: "Finish action review" })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(notifyMock).not.toHaveBeenCalled();
    expect(posts()).toHaveLength(1);
  });
  it("retains useful rows and blocks mutations after a main ledger read failure", async () => {
    let reads = 0;
    mockLedger(() => {
      if (++reads === 2) throw new Error("Read unavailable");
      return [job()];
    });
    render(Activity);
    await ready();
    await refresh();
    expect(screen.getByRole("alert").textContent).toBe("Read unavailable");
    expect(
      screen.getByRole("button", { name: "Retry" }).hasAttribute("disabled"),
    ).toBe(true);
    expect(posts()).toHaveLength(0);
  });
  for (const status of [403, 503])
    it(`keeps ledger available when operational logs return${status}`, async () => {
      mockLedger(
        () => [job()],
        () => receipt(),
        () => {
          throw new ApiErrorMock("Logs unavailable", status);
        },
      );
      render(Activity);
      await ready();
      await fireEvent.click(screen.getByRole("button", { name: "Logs" }));
      expect(
        screen.getByText(
          status === 403
            ? /requires an administrator/
            : /Service request log is unavailable/,
        ),
      ).toBeTruthy();
      expect(screen.queryByRole("alert")).toBeNull();
    });
  it("keeps attempt reads separate from newer expansion and mutation ownership", async () => {
    const old = deferred<unknown>(),
      write = deferred<unknown>();
    const rows = [
      job({
        id: "event-a",
        record_type: "outbox_event",
        retry_generation: 0,
        delivery_attempts: 1,
      }),
      job({
        id: "event-b",
        record_type: "outbox_event",
        retry_generation: 0,
        delivery_attempts: 1,
      }),
    ];
    mockLedger(
      () => rows,
      () => write.promise,
    );
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path, options) =>
      path === "/jobs/event-a/attempts" ? old.promise : original(path, options),
    );
    render(Activity);
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Attempts" })).toHaveLength(
        2,
      ),
    );
    const attempts = screen.getAllByRole("button", { name: "Attempts" });
    await fireEvent.click(attempts[0]);
    await fireEvent.click(attempts[1]);
    await settle();
    await fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[1]);
    old.reject(new Error("Old attempts"));
    await settle();
    expect(attempts[1].getAttribute("aria-expanded")).toBe("true");
    expect(
      screen.getByRole("button", { name: "Refresh" }).hasAttribute("disabled"),
    ).toBe(true);
    expect(notifyMock).not.toHaveBeenCalled();
    write.resolve(deliveryReceipt("event-b"));
    await settle();
    expect(posts()).toHaveLength(1);
  });
  for (const rejects of [false, true]) {
    it(`discards old ledger ${rejects ? "failure" : "success"} after session replacement`, async () => {
      const old = deferred<unknown>();
      let reads = 0;
      mockLedger(() => [job({ id: "fresh-run", kind: "fresh.job" })]);
      const original = apiMock.getMockImplementation()!;
      apiMock.mockImplementation((path, options) =>
        path === "/jobs?limit=200" && ++reads === 1
          ? old.promise
          : original(path, options),
      );
      render(Activity);
      await settle();
      setSession({ session_id: "s-new", role: "owner" });
      await ready();
      if (rejects) old.reject(new Error("Old read"));
      else old.resolve({ jobs: [job({ kind: "old.job" })] });
      await settle();
      expect(screen.queryByText("old · job")).toBeNull();
      expect(screen.getByText("fresh · job")).toBeTruthy();
      expect(screen.queryByRole("alert")).toBeNull();
    });
    it(`does not let an old write ${rejects ? "failure" : "success"} unlock a new scope action`, async () => {
      const old = deferred<unknown>(),
        fresh = deferred<unknown>();
      let writes = 0;
      mockLedger(
        () => [job()],
        () => (++writes === 1 ? old.promise : fresh.promise),
      );
      render(Activity);
      await fireEvent.click(await ready());
      setSession({ session_id: "s-new", device_id: "new-device" });
      await fireEvent.click(await ready());
      if (rejects) old.reject(new Error("Old write"));
      else old.resolve(receipt());
      await settle();
      expect(
        screen.getByRole("button", { name: "Retry" }).hasAttribute("disabled"),
      ).toBe(true);
      expect(notifyMock).not.toHaveBeenCalled();
      fresh.reject(new Error("New lost write"));
      await screen.findByRole("button", { name: "Retry same request" });
      expect(posts()).toHaveLength(2);
    });
    for (const operation of ["read", "write"] as const)
      it(`ignores unmounted ${operation} ${rejects ? "failure" : "success"}`, async () => {
        const pending = deferred<unknown>();
        mockLedger(
          () => [job()],
          () => pending.promise,
        );
        if (operation === "read") {
          const original = apiMock.getMockImplementation()!;
          apiMock.mockImplementation((path, options) =>
            path === "/jobs?limit=200"
              ? pending.promise
              : original(path, options),
          );
        }
        const view = render(Activity);
        if (operation === "write") await fireEvent.click(await ready());
        else await settle();
        view.unmount();
        if (rejects) pending.reject(new Error("Unmounted"));
        else
          pending.resolve(
            operation === "write" ? receipt() : { jobs: [job()] },
          );
        await settle();
        expect(notifyMock).not.toHaveBeenCalled();
        expect(gotoMock).not.toHaveBeenCalled();
      });
  }
});

const cursorOne = "00000000-0000-4000-8000-000000000023";
const cursorTwo = "00000000-0000-4000-8000-000000000022";
const olderPath = (cursor = cursorOne) =>
  `/activity?limit=200&cursor=${cursor}`;
const auditEvent = (id: string, action: string): ActivityEvent => ({
  id,
  action,
  subject_type: "node",
  subject_id: null,
  detail: {},
  occurred_at: "2026-10-06T12:00:00Z",
});
const auditFeed = (
  events: ActivityEvent[],
  next_cursor: string | null = cursorOne,
) => ({ events, next_cursor, next_before: "2026-10-06T12:00:00Z" });
function pagedLedger(
  first: () => unknown = () =>
    auditFeed([auditEvent(cursorOne, "audit.initial")]),
  older: () => unknown = () =>
    auditFeed([auditEvent(cursorTwo, "audit.older")], null),
  post: () => unknown = () => receipt(),
) {
  apiMock.mockImplementation((path: string, options?: { method?: string }) => {
    if (options?.method === "POST") return post();
    if (path === "/jobs?limit=200") return Promise.resolve({ jobs: [job()] });
    if (path === "/activity?limit=200") return Promise.resolve(first());
    if (path.startsWith("/activity?limit=200&cursor="))
      return Promise.resolve(older());
    if (path === "/diagnostics/logs?limit=200")
      return Promise.resolve({ entries: [] });
    if (path.endsWith("/attempts")) return Promise.resolve({ attempts: [] });
    throw new Error(`Unexpected API request ${path}`);
  });
}
async function auditReady() {
  await ready();
  await fireEvent.click(screen.getByRole("button", { name: "Audit trail" }));
  return screen.getByRole("button", {
    name: "Load older activity",
  });
}

describe("Activity audit continuation", () => {
  it("appends tied events once, advances only the audit cursor and serializes repeated clicks", async () => {
    const page = deferred<unknown>();
    pagedLedger(undefined, () => page.promise);
    render(Activity);
    const button = await auditReady();
    await fireEvent.click(button);
    await fireEvent.click(button);
    expect(
      apiMock.mock.calls.filter(([path]) => path === olderPath()),
    ).toHaveLength(1);
    expect(apiMock).toHaveBeenCalledWith(olderPath(), {
      headers: { "X-Pandary-Workspace-Id": "w" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Queue ledger" }));
    expect(screen.getByRole("button", { name: "Retry" })).toHaveProperty(
      "disabled",
      true,
    );
    page.resolve(
      auditFeed(
        [
          auditEvent(cursorOne, "audit.initial"),
          auditEvent(cursorTwo, "audit.older"),
          auditEvent(cursorTwo, "audit.older"),
        ],
        null,
      ),
    );
    await settle();
    await fireEvent.click(screen.getByRole("button", { name: "Audit trail" }));
    expect(screen.getAllByText("audit · initial")).toHaveLength(1);
    expect(screen.getAllByText("audit · older")).toHaveLength(1);
    expect(
      screen.queryByRole("button", { name: "Load older activity" }),
    ).toBeNull();
    expect(posts()).toHaveLength(0);
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/jobs?limit=200"),
    ).toHaveLength(1);
  });
  it("preserves rows and retries the exact cursor after a current page failure, including the Logs view", async () => {
    let requests = 0;
    pagedLedger(undefined, () =>
      ++requests === 1
        ? Promise.reject(new Error("Page unavailable"))
        : auditFeed([auditEvent(cursorTwo, "audit.older")], null),
    );
    render(Activity);
    await fireEvent.click(await auditReady());
    await screen.findByRole("alert");
    expect(screen.getByText("audit · initial")).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Logs" }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Load older activity" }),
    );
    await settle();
    expect(screen.getByText("audit · older")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(
      apiMock.mock.calls.filter(([path]) => path === olderPath()),
    ).toHaveLength(2);
    expect(posts()).toHaveLength(0);
    expect(notifyMock).not.toHaveBeenCalled();
  });
  for (const rejects of [false, true]) {
    it(`refresh invalidates held page ${rejects ? "failure" : "success"} without releasing a newer page lock`, async () => {
      const old = deferred<unknown>(),
        fresh = deferred<unknown>();
      let initial = 0,
        pages = 0;
      pagedLedger(
        () =>
          ++initial === 1
            ? auditFeed([auditEvent(cursorOne, "audit.initial")])
            : auditFeed([auditEvent(cursorTwo, "audit.fresh")], cursorTwo),
        () => (++pages === 1 ? old.promise : fresh.promise),
      );
      render(Activity);
      await fireEvent.click(await auditReady());
      await refresh();
      await fireEvent.click(
        screen.getByRole("button", {
          name: "Load older activity",
        }),
      );
      if (rejects) old.reject(new Error("Old page failed"));
      else old.resolve(auditFeed([auditEvent("old", "audit.stale")], null));
      await settle();
      expect(screen.queryByText("audit · stale")).toBeNull();
      expect(screen.queryByRole("alert")).toBeNull();
      expect(
        screen.getByRole("button", { name: "Loading older activity…" }),
      ).toHaveProperty("disabled", true);
      fresh.resolve(auditFeed([auditEvent("new", "audit.current")], null));
      await settle();
      expect(screen.getByText("audit · current")).toBeTruthy();
      expect(screen.queryByText("audit · initial")).toBeNull();
    });
    for (const field of ["session_id", "role"] as const) {
      it(`fences page ${rejects ? "error" : "success"} after same-workspace ${field} replacement`, async () => {
        const old = deferred<unknown>();
        let reads = 0;
        pagedLedger(
          () =>
            ++reads === 1
              ? auditFeed([auditEvent(cursorOne, "audit.private")])
              : auditFeed([auditEvent(cursorTwo, "audit.replacement")], null),
          () => old.promise,
        );
        render(Activity);
        await fireEvent.click(await auditReady());
        setSession({ [field]: "replacement" });
        await settle();
        if (rejects) old.reject(new Error("Private failure"));
        else
          old.resolve(
            auditFeed([auditEvent("old", "audit.private.older")], null),
          );
        await settle();
        expect(screen.queryByText("audit · private")).toBeNull();
        expect(screen.queryByText("audit · private · older")).toBeNull();
        expect(screen.getByText("audit · replacement")).toBeTruthy();
        expect(screen.queryByRole("alert")).toBeNull();
      });
    }
    it(`ignores unmounted continuation ${rejects ? "failure" : "success"}`, async () => {
      const old = deferred<unknown>();
      pagedLedger(undefined, () => old.promise);
      const view = render(Activity);
      await fireEvent.click(await auditReady());
      view.unmount();
      if (rejects) old.reject(new Error("Unmounted page"));
      else old.resolve(auditFeed([auditEvent("old", "audit.old")], null));
      await settle();
      expect(notifyMock).not.toHaveBeenCalled();
      expect(posts()).toHaveLength(0);
    });
  }
  it("confirmed-write readback replaces cursor/events while an invalidated earlier page stays pending", async () => {
    const old = deferred<unknown>();
    let reads = 0;
    pagedLedger(
      () =>
        auditFeed(
          [auditEvent(String(++reads), `audit.read${reads}`)],
          reads === 3 ? null : cursorOne,
        ),
      () => old.promise,
    );
    render(Activity);
    await fireEvent.click(await auditReady());
    await refresh();
    await fireEvent.click(screen.getByRole("button", { name: "Queue ledger" }));
    await fireEvent.click(await ready());
    await settle();
    old.resolve(auditFeed([auditEvent("old", "audit.stale")], cursorTwo));
    await settle();
    await fireEvent.click(screen.getByRole("button", { name: "Audit trail" }));
    expect(screen.getByText("audit · read3")).toBeTruthy();
    expect(screen.queryByText("audit · stale")).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Load older activity" }),
    ).toBeNull();
    expect(posts()).toHaveLength(1);
    expect(notifyMock).toHaveBeenCalledWith(
      "Retry request accepted.",
      "positive",
    );
  });
  it("does not invent continuation for legacy feeds and invalidates it when initial refresh fails", async () => {
    let reads = 0;
    pagedLedger(() =>
      ++reads === 1
        ? {
            events: [auditEvent(cursorOne, "audit.legacy")],
            next_before: "2026-10-06T12:00:00Z",
          }
        : Promise.reject(new Error("Initial refresh failed")),
    );
    render(Activity);
    await ready();
    await fireEvent.click(screen.getByRole("button", { name: "Audit trail" }));
    expect(
      screen.queryByRole("button", { name: "Load older activity" }),
    ).toBeNull();
    await refresh();
    expect(
      screen.queryByRole("button", { name: "Load older activity" }),
    ).toBeNull();
    expect(screen.getByText("audit · legacy")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain(
      "Initial refresh failed",
    );
  });
});
