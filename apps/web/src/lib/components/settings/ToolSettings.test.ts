// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ToolConnection, ToolPolicy } from "$lib/api/types";
import { confirmation } from "$lib/confirm.svelte";
import ToolSettings from "./ToolSettings.svelte";

const {
  apiMock,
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
    uuidMock: vi.fn(() => "connection-new"),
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
vi.mock("$lib/browserCrypto", () => ({ newUuid: uuidMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({ authState: auth }));

const catalogue = {
  tools: ["books.lookup", "web.search", "web.read"].map((name) => ({
    name,
    description: name,
    privacy_class: "public",
    default_timeout_seconds: 30,
    default_result_bytes: 1000,
  })),
};
function connection(
  id = "connection-new",
  overrides: Partial<ToolConnection> = {},
): ToolConnection {
  return {
    id,
    version: 3,
    adapter_type: "google_books",
    display_name: "Saved source",
    endpoint: null,
    credential_present: true,
    options: {},
    rate_limits: {},
    cache_policy: {},
    attribution_requirements: null,
    privacy_notes: null,
    lifecycle_state: "draft",
    health_state: "unknown",
    last_tested_at: null,
    ...overrides,
  };
}
function policy(overrides: Partial<ToolPolicy> = {}): ToolPolicy {
  return {
    id: "policy-1",
    stable_key: "research-default",
    revision: 1,
    display_name: "Catalogue research",
    maximum_calls: 5,
    maximum_wall_time_ms: 30_000,
    maximum_input_bytes: 64_000,
    maximum_output_bytes: 512_000,
    maximum_estimated_cost: null,
    permitted_domains: [],
    privacy_rules: {},
    lifecycle_state: "draft",
    grants: [],
    activated_at: null,
    ...overrides,
  };
}
let connections: ToolConnection[] = [];
let policies: ToolPolicy[] = [];
type Request = { method?: string; json?: Record<string, unknown> };
async function defaultApi(path: string, request?: Request): Promise<unknown> {
  if (path === "/tools") return catalogue;
  if (path === "/tool-connections" && request?.method === "POST") {
    const saved = connection(String(request.json?.id));
    connections.push(saved);
    return saved;
  }
  if (path === "/tool-policies" && request?.method === "POST") {
    const saved = policy();
    policies.push(saved);
    return saved;
  }
  if (path === "/tool-connections") return connections;
  if (path === "/tool-policies") return policies;
  throw new Error(`Unexpected API request: ${path}`);
}
beforeEach(() => {
  apiMock.mockReset().mockImplementation(defaultApi);
  notifyMock.mockReset();
  uuidMock.mockReset().mockReturnValue("connection-new");
  resetAuth();
  connections = [];
  policies = [];
});
afterEach(() => cleanup());
async function ready(): Promise<void> {
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Add source" })).toHaveProperty(
      "disabled",
      false,
    ),
  );
}
async function openConnection(adapter = "google_books"): Promise<void> {
  await ready();
  const trigger = screen.getByRole("button", { name: "Add source" });
  trigger.focus();
  await fireEvent.click(trigger);
  if (adapter !== "google_books")
    await fireEvent.change(screen.getByLabelText("Adapter"), {
      target: { value: adapter },
    });
}
async function fillKey(): Promise<void> {
  await fireEvent.input(screen.getByLabelText(/API key/), {
    target: { value: "  fixture-only-key  " },
  });
}
const writes = () =>
  apiMock.mock.calls.filter(([, request]) => request?.method === "POST");

describe("Tool settings", () => {
  it.each([
    "google_books",
    "open_library",
    "book_catalogues",
    "jina_search_reader",
    "jina_search",
  ])(
    "preserves the %s connection payload and clears the submitted secret",
    async (adapter) => {
      render(ToolSettings);
      await openConnection(adapter);
      if (adapter !== "open_library") await fillKey();
      if (["open_library", "book_catalogues"].includes(adapter))
        await fireEvent.input(screen.getByLabelText("Contact identity"), {
          target: { value: " contact@example.test " },
        });
      if (adapter !== "book_catalogues")
        await fireEvent.input(screen.getByLabelText(/Endpoint/), {
          target: { value: " https://example.test/source " },
        });
      if (adapter === "jina_search_reader")
        await fireEvent.input(screen.getByLabelText(/Reader endpoint/), {
          target: { value: " https://reader.example.test " },
        });
      if (adapter.startsWith("jina"))
        await fireEvent.input(
          screen.getByLabelText(/Estimated cost per request/),
          { target: { value: "0" } },
        );
      await fireEvent.input(screen.getByLabelText("Fresh for (hours)"), {
        target: { value: "2" },
      });
      await fireEvent.input(screen.getByLabelText("Privacy notes"), {
        target: { value: " bounded public queries " },
      });
      await fireEvent.click(
        screen.getByRole("button", { name: "Save connection" }),
      );
      await waitFor(() =>
        expect(notifyMock).toHaveBeenCalledWith(
          "Tool connection saved. Test it before a policy can use it.",
          "positive",
        ),
      );
      expect(writes()[0]).toEqual([
        "/tool-connections",
        {
          method: "POST",
          json: {
            id: "connection-new",
            adapter_type: adapter,
            display_name:
              adapter === "google_books"
                ? "Google Books"
                : adapter === "open_library"
                  ? "Open Library"
                  : adapter.startsWith("jina")
                    ? "Jina Search & Reader"
                    : "Book catalogues",
            endpoint:
              adapter === "book_catalogues"
                ? null
                : "https://example.test/source",
            credentials:
              adapter === "open_library"
                ? null
                : adapter === "google_books"
                  ? { google_books_api_key: "fixture-only-key" }
                  : { api_key: "fixture-only-key" },
            options: {
              ...(["open_library", "book_catalogues"].includes(adapter)
                ? { contact: "contact@example.test" }
                : {}),
              ...(adapter === "jina_search_reader"
                ? { reader_endpoint: "https://reader.example.test" }
                : {}),
              ...(adapter.startsWith("jina")
                ? { estimated_cost_per_call: 0 }
                : {}),
            },
            rate_limits: {
              requests_per_minute: adapter.startsWith("jina") ? 90 : 60,
              concurrency_limit: adapter === "open_library" ? 1 : 2,
            },
            cache_policy: {
              enabled: true,
              ttl_seconds: 7200,
              stale_if_error_seconds:
                (adapter.startsWith("jina") ? 168 : 336) * 3600,
              retention_class: "cache",
            },
            attribution_requirements:
              "Preserve source title, URL, and access time.",
            privacy_notes: "bounded public queries",
          },
        },
      ]);
      await openConnection();
      expect(screen.getByLabelText(/API key/)).toHaveProperty("value", "");
    },
  );

  it("preserves policy budgets, domain trimming and grant compatibility", async () => {
    connections = [
      connection("book-draft"),
      connection("book-active", {
        lifecycle_state: "active",
        health_state: "healthy",
      }),
      connection("search", { adapter_type: "jina_search" }),
      connection("reader", { adapter_type: "jina_search_reader" }),
    ];
    render(ToolSettings);
    await ready();
    await fireEvent.click(screen.getByRole("button", { name: "New policy" }));
    await fireEvent.input(screen.getByLabelText("Stable key"), {
      target: { value: "custom-research" },
    });
    await fireEvent.input(screen.getByLabelText("Display name"), {
      target: { value: " Custom policy " },
    });
    await fireEvent.input(screen.getByLabelText(/Maximum wall time/), {
      target: { value: "2" },
    });
    await fireEvent.input(screen.getByLabelText(/Maximum estimated cost/), {
      target: { value: "0" },
    });
    await fireEvent.input(screen.getByLabelText(/Permitted web domains/), {
      target: { value: " example.test, , books.example.test " },
    });
    const grantRows = Array.from(document.querySelectorAll(".grant-row"));
    expect(
      Array.from(
        grantRows[0].querySelectorAll("select:first-of-type option"),
      ).map((option) => (option as HTMLOptionElement).value),
    ).toEqual(["", "book-draft", "book-active"]);
    expect(
      Array.from(
        grantRows[2].querySelectorAll("select:first-of-type option"),
      ).map((option) => (option as HTMLOptionElement).value),
    ).toEqual(["", "reader"]);
    await fireEvent.click(
      screen.getByRole("button", { name: "Create policy revision" }),
    );
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toEqual([
      "/tool-policies",
      {
        method: "POST",
        json: {
          stable_key: "custom-research",
          display_name: "Custom policy",
          maximum_calls: 5,
          maximum_wall_time_ms: 2000,
          maximum_input_bytes: 64_000,
          maximum_output_bytes: 512_000,
          maximum_estimated_cost: 0,
          permitted_domains: ["example.test", "books.example.test"],
          privacy_rules: {
            allow_sensitive_queries: false,
            allow_automatic_book_fallback_queries: true,
            maximum_query_characters: 240,
          },
          grants: [
            {
              tool_name: "books.lookup",
              tool_connection_id: "book-active",
              execution_mode: "automatic",
              overrides: {},
            },
            {
              tool_name: "web.search",
              tool_connection_id: "search",
              execution_mode: "automatic",
              overrides: {},
            },
            {
              tool_name: "web.read",
              tool_connection_id: "reader",
              execution_mode: "automatic",
              overrides: {},
            },
          ],
        },
      },
    ]);
  });

  it("serializes all panel actions and handles failed test responses", async () => {
    connections = [
      connection("a", { display_name: "Source A" }),
      connection("b", { display_name: "Source B" }),
    ];
    let resolveAction: (result: unknown) => void = () => undefined;
    apiMock.mockImplementation(async (path: string, request?: Request) =>
      path.endsWith("/test")
        ? new Promise((resolve) => {
            resolveAction = resolve;
          })
        : defaultApi(path, request),
    );
    render(ToolSettings);
    await ready();
    const buttons = screen.getAllByRole("button", {
      name: "Test",
    });
    await fireEvent.click(buttons[0]);
    await fireEvent.click(buttons[1]);
    expect(writes()).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Add source" })).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByRole("button", { name: "New policy" })).toHaveProperty(
      "disabled",
      true,
    );
    resolveAction({ success: false, detail: "Test connection failed" });
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Test connection failed",
        "danger",
      ),
    );
    await ready();
    expect(writes()).toHaveLength(1);
  });

  it("locks pending form inputs, close and duplicate submissions", async () => {
    let resolveCreate: (result: unknown) => void = () => undefined;
    apiMock.mockImplementation(async (path: string, request?: Request) =>
      request?.method === "POST"
        ? new Promise((resolve) => {
            resolveCreate = resolve;
          })
        : defaultApi(path, request),
    );
    render(ToolSettings);
    await openConnection();
    await fillKey();
    const dialog = screen.getByRole("dialog");
    const form = dialog.querySelector("form") as HTMLFormElement;
    await fireEvent.submit(form);
    await fireEvent.submit(form);
    expect(writes()).toHaveLength(1);
    expect(screen.getByLabelText(/API key/)).toHaveProperty("disabled", true);
    await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBe(dialog);
    resolveCreate(connection());
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it.each(["connection", "policy"])(
    "refreshes after a confirmed %s write without another POST",
    async (kind) => {
      let reads = 0;
      apiMock.mockImplementation(async (path: string, request?: Request) => {
        if (
          path === "/tool-connections" &&
          request?.method !== "POST" &&
          ++reads === 2
        )
          throw new Error("List unavailable");
        return defaultApi(path, request);
      });
      render(ToolSettings);
      await ready();
      if (kind === "connection") {
        await openConnection();
        await fillKey();
        await fireEvent.click(
          screen.getByRole("button", { name: "Save connection" }),
        );
      } else {
        await fireEvent.click(
          screen.getByRole("button", { name: "New policy" }),
        );
        await fireEvent.click(
          screen.getByRole("button", { name: "Create policy revision" }),
        );
      }
      await screen.findByText(/The settings could not be refreshed/);
      await waitFor(() =>
        expect(
          screen.getByRole("button", { name: "Refresh settings" }),
        ).toHaveProperty("disabled", false),
      );
      await fireEvent.click(
        screen.getByRole("button", { name: "Refresh settings" }),
      );
      await waitFor(() =>
        expect(
          screen.queryByText(/The settings could not be refreshed/),
        ).toBeNull(),
      );
      expect(writes()).toHaveLength(1);
      expect(
        notifyMock.mock.calls.filter(([, tone]) => tone === "positive"),
      ).toHaveLength(1);
    },
  );

  it("reconciles an ambiguous connection by its submitted ID without replaying credentials", async () => {
    apiMock.mockImplementation(async (path: string, request?: Request) => {
      if (request?.method === "POST") {
        connections.push(connection(String(request.json?.id)));
        throw new TypeError("Response lost");
      }
      return defaultApi(path, request);
    });
    render(ToolSettings);
    await openConnection();
    await fillKey();
    await fireEvent.click(
      screen.getByRole("button", { name: "Save connection" }),
    );
    await screen.findByText(/Could not confirm the connection/);
    expect(
      screen.getByRole("button", { name: "Save connection" }),
    ).toHaveProperty("disabled", true);
    await fireEvent.click(
      screen.getByRole("button", { name: "Refresh settings" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(writes()).toHaveLength(1);
    expect(uuidMock).toHaveBeenCalledTimes(1);
    await openConnection();
    expect(screen.getByLabelText(/API key/)).toHaveProperty("value", "");
  });

  it("keeps an ambiguous policy uncertain after readback and labels a new submission as another revision", async () => {
    let posts = 0;
    apiMock.mockImplementation(async (path: string, request?: Request) => {
      if (path === "/tool-policies" && request?.method === "POST") {
        policies.push(policy({ revision: ++posts, id: `policy-${posts}` }));
        if (posts === 1) throw new TypeError("Response lost");
        return policies.at(-1);
      }
      return defaultApi(path, request);
    });
    render(ToolSettings);
    await ready();
    await fireEvent.click(screen.getByRole("button", { name: "New policy" }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Create policy revision" }),
    );
    await screen.findByText(/Could not confirm the policy revision/);
    expect(
      screen.getByRole("button", { name: "Create another policy revision" }),
    ).toHaveProperty("disabled", true);
    await fireEvent.click(
      screen.getByRole("button", { name: "Refresh settings" }),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Create another policy revision" }),
      ).toHaveProperty("disabled", false),
    );
    expect(screen.getByText(/A revision may already exist/)).toBeTruthy();
    expect(writes()).toHaveLength(1);
    await fireEvent.click(
      screen.getByRole("button", { name: "Create another policy revision" }),
    );
    await waitFor(() => expect(posts).toBe(2));
  });

  it("allows a rejected request to be corrected and clears secrets on Escape", async () => {
    apiMock.mockImplementation(async (path: string, request?: Request) =>
      request?.method === "POST"
        ? Promise.reject(new ApiErrorMock("Correct the endpoint", 422))
        : defaultApi(path, request),
    );
    render(ToolSettings);
    await openConnection();
    await fillKey();
    await fireEvent.click(
      screen.getByRole("button", { name: "Save connection" }),
    );
    await screen.findByText("Correct the endpoint");
    expect(
      screen.getByRole("button", { name: "Save connection" }),
    ).toHaveProperty("disabled", false);
    await fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Add source" }),
      ),
    );
    await openConnection();
    expect(screen.getByLabelText(/API key/)).toHaveProperty("value", "");
  });

  it("does not load or expose tool administration for members", () => {
    setSession({ role: "member" });
    render(ToolSettings);
    expect(screen.getByText(/Only workspace owners and admins/)).toBeTruthy();
    expect(apiMock).not.toHaveBeenCalled();
  });

  it("discards a late read after a same-role identity change", async () => {
    let reads = 0;
    let resolveRead: (value: unknown) => void = () => undefined;
    apiMock.mockImplementation(async (path: string, request?: Request) => {
      if (path === "/tool-connections" && ++reads === 1)
        return new Promise((resolve) => {
          resolveRead = resolve;
        });
      return defaultApi(path, request);
    });
    render(ToolSettings);
    await waitFor(() => expect(reads).toBe(1));
    setSession({
      account_id: "b",
      workspace_id: "new",
      session_id: "new-session",
    });
    await ready();
    resolveRead([connection("old", { display_name: "Old private source" })]);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByText("Old private source")).toBeNull();
  });

  it.each(["session", "unmount"])(
    "discards a late creation response after %s",
    async (change) => {
      let resolveCreate: (value: unknown) => void = () => undefined;
      apiMock.mockImplementation(async (path: string, request?: Request) =>
        request?.method === "POST"
          ? new Promise((resolve) => {
              resolveCreate = resolve;
            })
          : defaultApi(path, request),
      );
      const component = render(ToolSettings);
      await openConnection();
      await fillKey();
      await fireEvent.click(
        screen.getByRole("button", { name: "Save connection" }),
      );
      if (change === "unmount") component.unmount();
      else {
        setSession({
          account_id: "b",
          workspace_id: "new",
          session_id: "new-session",
        });
        await ready();
      }
      const callsBefore = apiMock.mock.calls.length;
      resolveCreate(connection());
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(notifyMock).not.toHaveBeenCalled();
      expect(apiMock).toHaveBeenCalledTimes(callsBefore);
      if (change === "session") {
        await openConnection();
        expect(screen.getByLabelText(/API key/)).toHaveProperty("value", "");
      }
    },
  );
});

describe("changing a saved connection", () => {
  const answer = async (yes: boolean) => {
    await waitFor(() => expect(confirmation.current).not.toBeNull());
    confirmation.current?.resolve(yes);
    confirmation.current = null;
  };
  const changed: Record<string, (request?: Request) => unknown> = {
    "/tool-connections/books/retire": () => {
      connections = [{ ...connections[0], lifecycle_state: "retired" }];
      return connections[0];
    },
    "/tool-connections/books/restore": () => {
      connections = [{ ...connections[0], lifecycle_state: "draft" }];
      return connections[0];
    },
    "/tool-connections/books": (request) => {
      connections = [{ ...connections[0], ...request?.json }];
      return connections[0];
    },
    "/tool-connections/books/rotate-credentials": () => ({
      success: false,
      detail: "Replacement credentials could not be validated.",
    }),
  };

  beforeEach(() => {
    connections = [
      connection("books", {
        lifecycle_state: "active",
        rate_limits: { requests_per_minute: 60, concurrency_limit: 2 },
        cache_policy: {
          enabled: true,
          ttl_seconds: 604_800,
          stale_if_error_seconds: 1_209_600,
          retention_class: "cache",
        },
      }),
    ];
    apiMock.mockImplementation(async (path: string, request?: Request) =>
      changed[path] ? changed[path](request) : defaultApi(path, request),
    );
  });

  it("retires after asking, and restores from the retired list", async () => {
    render(ToolSettings);
    await ready();
    const retire = await screen.findByRole("button", {
      name: "Retire Saved source",
    });
    await fireEvent.click(retire);
    await answer(false);
    expect(writes()).toHaveLength(0);

    await fireEvent.click(retire);
    await answer(true);
    await screen.findByText("No external source configured");
    await ready();
    await fireEvent.click(
      await screen.findByRole("button", { name: "Restore Saved source" }),
    );
    await screen.findByRole("button", { name: "Test" });
    expect(writes().map(([path]) => path)).toEqual([
      "/tool-connections/books/retire",
      "/tool-connections/books/restore",
    ]);
  });

  it("renames an active connection and sends nothing else", async () => {
    render(ToolSettings);
    await ready();
    await fireEvent.click(
      await screen.findByRole("button", { name: "Edit Saved source" }),
    );
    expect(screen.queryByLabelText("Requests per minute")).toBeNull();
    await fireEvent.input(screen.getByLabelText("Name"), {
      target: { value: "Library books" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Library books");
    expect(apiMock).toHaveBeenCalledWith("/tool-connections/books", {
      method: "PATCH",
      json: { expected_version: 3, display_name: "Library books" },
    });
  });

  it("changes the settings of a connection that is not in use", async () => {
    connections = [{ ...connections[0], lifecycle_state: "tested" }];
    render(ToolSettings);
    await ready();
    await fireEvent.click(
      await screen.findByRole("button", { name: "Edit Saved source" }),
    );
    await fireEvent.input(screen.getByLabelText("Requests per minute"), {
      target: { value: "30" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(apiMock).toHaveBeenCalledWith("/tool-connections/books", {
      method: "PATCH",
      json: {
        expected_version: 3,
        rate_limits: { requests_per_minute: 30, concurrency_limit: 2 },
      },
    });
  });

  it("keeps the window open when a new key fails its check", async () => {
    render(ToolSettings);
    await ready();
    await fireEvent.click(
      await screen.findByRole("button", {
        name: "Replace the key of Saved source",
      }),
    );
    await fireEvent.input(screen.getByLabelText("New API key"), {
      target: { value: " fixture-only-key " },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Check and save" }),
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "The stored key is still in use.",
    );
    expect(
      (writes().at(-1)?.[1] as Request | undefined)?.json?.credentials,
    ).toEqual({ google_books_api_key: "fixture-only-key" });
  });
});
