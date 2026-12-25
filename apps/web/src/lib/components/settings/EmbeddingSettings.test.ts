// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { EmbeddingModelRevision, ModelEndpoint } from "$lib/api/types";
import {
  embeddingDraftFor,
  embeddingProjectionPayload,
  usableEmbeddingEndpoints,
  buildProgress,
} from "$lib/embeddingProjections";
import EmbeddingSettings from "./EmbeddingSettings.svelte";

const { apiMock, notifyMock, auth, setSession, resetAuth, ApiErrorMock } =
  vi.hoisted(() => {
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
        device_id: null,
        role: "admin",
      },
    };
    const setSession = (overrides: Partial<typeof state.session>) => {
      state = { ...state, session: { ...state.session, ...overrides } };
      for (const listener of listeners) listener(state);
    };
    return {
      apiMock: vi.fn(),
      notifyMock: vi.fn(),
      setSession,
      resetAuth: () => {
        listeners.clear();
        state = {
          status: "authenticated",
          session: {
            account_id: "a",
            workspace_id: "w",
            session_id: "s",
            device_id: null,
            role: "admin",
          },
        };
      },
      auth: {
        subscribe: (listener: (value: unknown) => void) => {
          listeners.add(listener);
          listener(state);
          return () => listeners.delete(listener);
        },
      },
      ApiErrorMock,
    };
  });
vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: ApiErrorMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({ authState: auth }));

const { uuidMock } = vi.hoisted(() => ({ uuidMock: vi.fn() }));
vi.mock("$lib/browserCrypto", () => ({ newUuid: uuidMock }));

function revision(
  overrides: Partial<EmbeddingModelRevision> = {},
): EmbeddingModelRevision {
  return {
    id: "revision-1",
    stable_key: "catalogue-search",
    revision: 2,
    endpoint_id: "endpoint-1",
    endpoint_alias: "Qwen embeddings",
    model_identifier: "qwen3-embedding-8b",
    modality: "multimodal",
    dimensions: 4096,
    normalized: true,
    distance_metric: "cosine",
    license_metadata: {},
    lifecycle_state: "active",
    test_status: "passed",
    test_detail: "Probe passed",
    active_generation: 11,
    build_id: "build-12",
    build_status: "building",
    build_generation: 12,
    build_progress_known: true,
    expected_nodes: 10,
    completed_nodes: 8,
    failed_nodes: 0,
    build_purged_at: null,
    indexed_nodes: 10,
    indexed_media: 7,
    activated_at: "2026-08-08T12:00:00Z",
    retired_at: null,
    created_at: "2026-08-08T11:00:00Z",
    updated_at: "2026-08-08T12:05:00Z",
    ...overrides,
  };
}

function mockLoads(...responses: EmbeddingModelRevision[][]): void {
  let revisionRequest = 0;
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/models") return [];
    if (path === "/embedding-models") {
      const response =
        responses[Math.min(revisionRequest, responses.length - 1)];
      revisionRequest += 1;
      return response;
    }
    throw new Error(`Unexpected API request: ${path}`);
  });
}

beforeEach(() => {
  resetAuth();
  uuidMock.mockReset().mockReturnValue("projection-new");
  apiMock.mockReset();
  notifyMock.mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("embedding projection build status", () => {
  it("separates a shadow build from the generation still serving search", async () => {
    mockLoads([revision()]);
    render(EmbeddingSettings);

    expect(await screen.findByText("Building generation 12")).toBeTruthy();
    expect(screen.getByText("8 / 10 items complete")).toBeTruthy();
    expect(
      screen.getByText(
        "Search continues to serve generation 11 until every item in this shadow generation finishes.",
      ),
    ).toBeTruthy();

    const progress = screen.getByRole("progressbar", {
      name: "Embedding generation 12 progress",
    });
    expect(progress.getAttribute("aria-valuenow")).toBe("80");
    expect(
      screen.getByRole("button", { name: "Rebuild running" }),
    ).toHaveProperty("disabled", true);
  });

  it("explains a failed initial activation and offers a fresh retry", async () => {
    const failed = revision({
      lifecycle_state: "tested",
      active_generation: null,
      build_status: "failed",
      build_generation: 3,
      expected_nodes: 12,
      completed_nodes: 11,
      failed_nodes: 1,
      indexed_nodes: 0,
      indexed_media: 0,
    });
    mockLoads([failed]);
    render(EmbeddingSettings);

    expect(await screen.findByText("Failed generation 3")).toBeTruthy();
    expect(screen.getByText("11 / 12 items complete · 1 failed")).toBeTruthy();
    expect(
      screen.getByText(
        "This generation was not activated. Semantic search remains unavailable. Review Activity and server logs, resolve the failed job or provider issue, then start a fresh build.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Retry activation" }),
    ).toBeTruthy();
  });

  it("polls a running build until the new generation is serving", async () => {
    vi.useFakeTimers();
    mockLoads(
      [revision()],
      [
        revision({
          active_generation: 12,
          build_status: "serving",
          completed_nodes: 10,
          indexed_nodes: 10,
        }),
      ],
    );
    render(EmbeddingSettings);

    await vi.advanceTimersByTimeAsync(1);
    await tick();
    expect(screen.getByText("Building generation 12")).toBeTruthy();

    await vi.advanceTimersByTimeAsync(3_000);
    await tick();
    expect(screen.getByText("Serving generation 12")).toBeTruthy();

    expect(screen.getByText("10 / 10 items complete")).toBeTruthy();
    expect(
      screen.getByText(
        "This is the generation currently used for semantic retrieval.",
      ),
    ).toBeTruthy();
    expect(apiMock).toHaveBeenCalledTimes(3);
  });

  it("does not invent progress for a serving generation migrated from legacy data", async () => {
    mockLoads([
      revision({
        active_generation: 4,
        build_status: "serving",
        build_generation: 4,
        build_progress_known: false,
        expected_nodes: 0,
        completed_nodes: 0,
      }),
    ]);
    render(EmbeddingSettings);

    expect(await screen.findByText("Serving generation 4")).toBeTruthy();
    expect(screen.getByText("Historical progress not recorded")).toBeTruthy();
    expect(
      screen.getByText(
        "This legacy generation can serve search, but its original completion total was not recorded. Start a fresh rebuild to establish audited progress.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("0 / 0 items complete")).toBeNull();
  });
});

describe("embedding settings teardown", () => {
  for (const phase of ["initial load", "build poll"] as const) {
    for (const outcome of ["resolve", "reject"] as const) {
      it(`does not restart polling after a late ${phase} ${outcome}`, async () => {
        vi.useFakeTimers();
        let resolve!: (value: EmbeddingModelRevision[]) => void;
        let reject!: (reason: Error) => void;
        const pending = new Promise<EmbeddingModelRevision[]>((yes, no) => {
          resolve = yes;
          reject = no;
        });
        let reads = 0;
        apiMock.mockImplementation((path: string) => {
          if (path === "/models") return Promise.resolve([]);
          if (path === "/embedding-models") {
            reads += 1;
            return phase === "build poll" && reads === 1
              ? Promise.resolve([revision()])
              : pending;
          }
          throw new Error(`Unexpected request: ${path}`);
        });
        const view = render(EmbeddingSettings);
        await vi.advanceTimersByTimeAsync(1);
        await tick();
        if (phase === "build poll") {
          await vi.advanceTimersByTimeAsync(3_000);
          expect(reads).toBe(2);
        }
        view.unmount();
        const callsAtUnmount = apiMock.mock.calls.length;
        if (outcome === "resolve") resolve([revision()]);
        else reject(new Error("Late read failed"));
        await vi.advanceTimersByTimeAsync(1);
        await tick();
        expect(vi.getTimerCount()).toBe(0);
        await vi.advanceTimersByTimeAsync(12_000);
        expect(apiMock).toHaveBeenCalledTimes(callsAtUnmount);
        expect(notifyMock).not.toHaveBeenCalled();
      });
    }
  }

  for (const outcome of ["resolve", "reject"] as const) {
    it(`ignores an action ${outcome} after unmount`, async () => {
      let resolve!: (value: { success: boolean; detail: string }) => void;
      let reject!: (reason: Error) => void;
      const pending = new Promise<{ success: boolean; detail: string }>(
        (yes, no) => {
          resolve = yes;
          reject = no;
        },
      );
      apiMock.mockImplementation((path: string) => {
        if (path === "/models") return Promise.resolve([]);
        if (path === "/embedding-models")
          return Promise.resolve([
            revision({ build_status: "serving", lifecycle_state: "draft" }),
          ]);
        if (path === "/embedding-models/revision-1/test") return pending;
        throw new Error(`Unexpected request: ${path}`);
      });
      const view = render(EmbeddingSettings);
      await fireEvent.click(
        await screen.findByRole("button", { name: "Test" }),
      );
      expect(apiMock).toHaveBeenCalledTimes(3);
      view.unmount();
      if (outcome === "resolve")
        resolve({ success: true, detail: "Late probe" });
      else reject(new Error("Late action failed"));
      await pending.catch(() => undefined);
      await tick();
      expect(apiMock).toHaveBeenCalledTimes(3);
      expect(notifyMock).not.toHaveBeenCalled();
    });
  }
});

const endpoint: ModelEndpoint = {
  id: "endpoint-1",
  version: 1,
  connection_id: "provider",
  provider_model_id: "mock-embed",
  display_alias: "Mock embeddings",
  revision: 1,
  api_dialect: "openai_embeddings",
  lifecycle_state: "active",
  context_limit: null,
  output_limit: null,
  pricing: {},
  rate_limits: {},
  reasoning_mapping: {},
  default_parameters: { output_dimensionality: 3, license: "Apache-2.0" },
  capabilities: [
    {
      id: "cap-text",
      key: "embedding.text",
      declared_value: true,
      observed_value: true,
      effective_value: true,
      administrator_override: false,
      test_status: "passed",
      last_verified_at: null,
      test_detail: {},
    },
  ],
  activated_at: null,
  retired_at: null,
  created_at: "2026-10-06T10:00:00Z",
  updated_at: "2026-10-06T10:00:00Z",
};
function pending<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
function writes() {
  return apiMock.mock.calls.filter(([, options]) => options?.method);
}
function serveProjections(rows = [revision({ build_status: "serving" })]) {
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/models") return [endpoint];
    if (path === "/embedding-models") return rows;
    throw new Error(`Unexpected API request: ${path}`);
  });
}
async function ready() {
  const add = await screen.findByRole("button", { name: "Add projection" });
  await waitFor(() => expect(add.hasAttribute("disabled")).toBe(false));
  expect(add.getAttribute("title")).toBe("Add a search projection");
  expect(add.textContent?.trim()).toBe("");
  return add;
}
async function openCreate() {
  const add = await ready();
  add.focus();
  await fireEvent.click(add);
  const dialog = await screen.findByRole("dialog");
  await waitFor(() =>
    expect(document.activeElement).toBe(
      within(dialog).getByLabelText("Stable projection key"),
    ),
  );
  return dialog;
}

describe("embedding mappings and operation recovery", () => {
  it("keeps defaults/payloads immutable and filters active embedding dialects", () => {
    const choices = Object.freeze([
      Object.freeze(endpoint),
      { ...endpoint, id: "retired", lifecycle_state: "retired" },
      { ...endpoint, id: "chat", api_dialect: "chat_completions" },
    ]);
    expect(usableEmbeddingEndpoints(choices).map((item) => item.id)).toEqual([
      endpoint.id,
    ]);
    const draft = embeddingDraftFor(endpoint);
    draft.stableKey = " catalogue-search ";
    const rows = Object.freeze([
      Object.freeze(revision()),
      Object.freeze(revision({ revision: 4, retired_at: "yesterday" })),
    ]);
    const body = embeddingProjectionPayload(draft, rows, "projection-id");
    draft.licenseName = "changed";
    draft.dimensions = 9;
    expect(body).toMatchObject({
      id: "projection-id",
      stable_key: "catalogue-search",
      revision: 5,
      endpoint_id: endpoint.id,
      modality: "text",
      dimensions: 3,
      license_metadata: { license: "Apache-2.0" },
    });
    expect(
      embeddingDraftFor({
        ...endpoint,
        default_parameters: { output_dimensionality: 0, dimensions: 6 },
      }).dimensions,
    ).toBe(6);
    expect(
      buildProgress(revision({ build_status: "serving", expected_nodes: 0 })),
    ).toBe(100);
  });

  it("clears a cancelled draft and contains modal keyboard focus", async () => {
    serveProjections();
    render(EmbeddingSettings);
    const dialog = await openCreate();
    const close = within(dialog).getByRole("button", { name: "Close" });
    const save = within(dialog).getByRole("button", {
      name: "Save projection",
    });
    close.focus();
    await fireEvent.keyDown(dialog, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(save);
    await fireEvent.keyDown(dialog, { key: "Tab" });
    expect(document.activeElement).toBe(close);
    await fireEvent.input(
      within(dialog).getByLabelText("Stable projection key"),
      { target: { value: "draft-name" } },
    );
    await fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Add projection" }),
      ),
    );
    const reopened = await openCreate();
    expect(
      within(reopened).getByLabelText<HTMLInputElement>("Stable projection key")
        .value,
    ).toBe("catalogue-search");
    expect(writes()).toHaveLength(0);
  });

  it("serializes create, locks the draft/close and snapshots numeric fields", async () => {
    serveProjections();
    const original = apiMock.getMockImplementation()!;
    const held = pending<EmbeddingModelRevision>();
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method ? held.promise : original(path, options),
    );
    render(EmbeddingSettings);
    const dialog = await openCreate();
    await fireEvent.input(within(dialog).getByLabelText("Vector dimensions"), {
      target: { value: "9" },
    });
    const form = dialog.querySelector("form")!;
    await fireEvent.submit(form);
    await fireEvent.submit(form);
    await fireEvent.keyDown(dialog, { key: "Escape" });
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(
      within(dialog)
        .getByLabelText("Stable projection key")
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(writes()).toHaveLength(1);
    expect(writes()[0][1].json).toMatchObject({
      id: "projection-new",
      revision: 3,
      dimensions: 9,
    });
    held.resolve(revision({ id: "projection-new" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(notifyMock).toHaveBeenCalledWith(
      "Search projection created. Test it before activation.",
      "positive",
    );
  });

  it.each([409, 408, 503])(
    "requires a fresh read/close/review for create status %s without replay",
    async (status) => {
      serveProjections();
      const original = apiMock.getMockImplementation()!;
      let submitted = false;
      apiMock.mockImplementation(
        (path: string, options?: { method?: string }) => {
          if (options?.method) {
            submitted = true;
            return Promise.reject(new ApiErrorMock("changed or lost", status));
          }
          if (path === "/embedding-models" && submitted)
            return Promise.resolve([
              revision({
                id: "projection-new",
                revision: 3,
                build_status: "serving",
              }),
            ]);
          return original(path, options);
        },
      );
      render(EmbeddingSettings);
      const dialog = await openCreate();
      await fireEvent.submit(dialog.querySelector("form")!);
      await fireEvent.click(
        await within(dialog).findByRole("button", {
          name: "Refresh projections",
        }),
      );
      const close = await within(dialog).findByRole("button", {
        name: "Close and review projections",
      });
      await waitFor(() =>
        expect(
          within(dialog)
            .getByRole("button", { name: "Save projection" })
            .hasAttribute("disabled"),
        ).toBe(true),
      );
      expect(writes()).toHaveLength(1);
      expect(notifyMock).not.toHaveBeenCalled();
      await fireEvent.click(close);
      const finish = await screen.findByRole("button", {
        name: "Finish projection review",
      });
      expect(
        screen.getByText(/Current projections and generations do not confirm/),
      ).toBeTruthy();
      await fireEvent.click(finish);
      uuidMock.mockReturnValue("projection-another");
      const next = await openCreate();
      expect(
        within(next).getByLabelText<HTMLInputElement>("Revision").value,
      ).toBe("4");
      await fireEvent.submit(next.querySelector("form")!);
      expect(writes()).toHaveLength(2);
      expect(writes()[1][1].json).toMatchObject({
        id: "projection-another",
        revision: 4,
      });
    },
  );

  it("blocks a new build after lost rebuild response even when readback is serving", async () => {
    serveProjections();
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method
        ? Promise.reject(new Error("lost rebuild response"))
        : original(path, options),
    );
    render(EmbeddingSettings);
    await ready();
    await fireEvent.click(screen.getByRole("button", { name: "Rebuild" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Refresh projections" }),
    );
    await screen.findByRole("button", { name: "Finish projection review" });
    expect(writes()).toHaveLength(1);
    expect(notifyMock).not.toHaveBeenCalled();
    expect(
      screen.getByRole("button", { name: "Rebuild" }).hasAttribute("disabled"),
    ).toBe(true);
    await fireEvent.click(
      screen.getByRole("button", { name: "Finish projection review" }),
    );
    expect(
      screen.getByRole("button", { name: "Start new rebuild" }),
    ).toBeTruthy();
    expect(writes()).toHaveLength(1);
  });

  it.each([true, false])(
    "separates accepted/probe-failed action from refresh failure (success=%s)",
    async (success) => {
      serveProjections([
        revision({
          lifecycle_state: "draft",
          build_status: null,
          active_generation: null,
        }),
      ]);
      const original = apiMock.getMockImplementation()!;
      let failRead = false;
      apiMock.mockImplementation(
        (path: string, options?: { method?: string }) => {
          if (options?.method) {
            failRead = true;
            return Promise.resolve({
              success,
              detail: success ? "Probe passed" : "Probe rejected",
            });
          }
          if (path === "/embedding-models" && failRead) {
            failRead = false;
            return Promise.reject(new Error("List unavailable"));
          }
          return original(path, options);
        },
      );
      render(EmbeddingSettings);
      await ready();
      await fireEvent.click(screen.getByRole("button", { name: "Test" }));
      await screen.findByText(
        success ? /The operation was accepted, but/ : /The probe failed, but/,
      );
      expect(notifyMock).toHaveBeenCalledWith(
        success ? "Probe passed" : "Probe rejected",
        success ? "positive" : "danger",
      );
      expect(
        screen.getByRole("button", { name: "Test" }).hasAttribute("disabled"),
      ).toBe(true);
      await fireEvent.click(
        screen.getByRole("button", { name: "Refresh projections" }),
      );
      await ready();
      expect(writes()).toHaveLength(1);
    },
  );

  it("keeps 422 correctable and rejects empty numeric bindings before POST", async () => {
    serveProjections();
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method
        ? Promise.reject(new ApiErrorMock("Endpoint mismatch", 422))
        : original(path, options),
    );
    render(EmbeddingSettings);
    const dialog = await openCreate();
    await fireEvent.input(within(dialog).getByLabelText("Vector dimensions"), {
      target: { value: "" },
    });
    await fireEvent.submit(dialog.querySelector("form")!);
    expect(writes()).toHaveLength(0);
    await fireEvent.input(within(dialog).getByLabelText("Vector dimensions"), {
      target: { value: "3" },
    });
    await fireEvent.submit(dialog.querySelector("form")!);
    await screen.findByText("Endpoint mismatch");
    expect(
      within(dialog)
        .getByLabelText("Stable projection key")
        .hasAttribute("disabled"),
    ).toBe(false);
    expect(
      screen.queryByRole("button", { name: "Finish projection review" }),
    ).toBeNull();
  });

  it("lets manual refresh supersede a held poll without stale status replacing newer state", async () => {
    vi.useFakeTimers();
    const held = pending<EmbeddingModelRevision[]>();
    let reads = 0;
    apiMock.mockImplementation((path: string) => {
      if (path === "/models") return Promise.resolve([endpoint]);
      reads += 1;
      return reads === 1
        ? Promise.resolve([revision()])
        : reads === 2
          ? held.promise
          : Promise.resolve([
              revision({ build_status: "serving", active_generation: 12 }),
            ]);
    });
    render(EmbeddingSettings);
    await vi.advanceTimersByTimeAsync(1);
    await tick();
    await vi.advanceTimersByTimeAsync(3000);
    expect(reads).toBe(2);
    await fireEvent.click(
      screen.getByRole("button", { name: "Refresh embedding projections" }),
    );
    await vi.advanceTimersByTimeAsync(1);
    await tick();
    expect(screen.getByText("Serving generation 12")).toBeTruthy();
    held.resolve([revision()]);
    await vi.advanceTimersByTimeAsync(1);
    await tick();
    expect(screen.queryByText("Building generation 12")).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("keeps useful build status but visibly blocks mutations after poll failure", async () => {
    vi.useFakeTimers();
    let reads = 0;
    apiMock.mockImplementation((path: string) => {
      if (path === "/models") return Promise.resolve([endpoint]);
      reads += 1;
      return reads === 2
        ? Promise.reject(new Error("Poll unavailable"))
        : Promise.resolve([revision()]);
    });
    render(EmbeddingSettings);
    await vi.advanceTimersByTimeAsync(1);
    await tick();
    await vi.advanceTimersByTimeAsync(3000);
    await tick();
    expect(screen.getByText("Building generation 12")).toBeTruthy();
    expect(screen.getByText("Poll unavailable")).toBeTruthy();
    expect(
      screen
        .getByRole("button", { name: "Add projection" })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
    await fireEvent.click(
      screen.getByRole("button", { name: "Refresh projections" }),
    );
    await vi.advanceTimersByTimeAsync(1);
    await tick();
    expect(screen.queryByText("Poll unavailable")).toBeNull();
    expect(vi.getTimerCount()).toBe(1);
  });

  it("rejects old-session list/endpoint results and clears the editor on role change", async () => {
    const held = pending<EmbeddingModelRevision[]>();
    let newer = false;
    apiMock.mockImplementation((path: string) =>
      path === "/models"
        ? Promise.resolve([endpoint])
        : newer
          ? Promise.resolve([
              revision({ build_status: "serving", active_generation: 20 }),
            ])
          : held.promise,
    );
    render(EmbeddingSettings);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(2));
    newer = true;
    setSession({ workspace_id: "next" });
    await openCreate();
    held.resolve([revision()]);
    await tick();
    expect(screen.queryByText("Building generation 12")).toBeNull();
    setSession({ role: "member" });
    await tick();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText("Serving generation 20")).toBeNull();
    expect(
      screen.getByText(/Only workspace owners and administrators/),
    ).toBeTruthy();
  });

  it.each(["resolve", "reject"])(
    "ignores late create %s after session replacement",
    async (outcome) => {
      serveProjections();
      const original = apiMock.getMockImplementation()!;
      const held = pending<EmbeddingModelRevision>();
      apiMock.mockImplementation(
        (path: string, options?: { method?: string }) =>
          options?.method ? held.promise : original(path, options),
      );
      render(EmbeddingSettings);
      const dialog = await openCreate();
      await fireEvent.submit(dialog.querySelector("form")!);
      setSession({ session_id: "replacement" });
      await tick();
      if (outcome === "resolve") held.resolve(revision());
      else held.reject(new Error("late error"));
      await tick();
      await ready();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(notifyMock).not.toHaveBeenCalled();
    },
  );

  it("does not issue admin reads for a member", async () => {
    setSession({ role: "member" });
    render(EmbeddingSettings);
    await screen.findByText(/Only workspace owners and administrators/);
    expect(apiMock).not.toHaveBeenCalled();
    expect(
      screen
        .getByRole("button", { name: "Add projection" })
        .hasAttribute("disabled"),
    ).toBe(true);
  });
});
