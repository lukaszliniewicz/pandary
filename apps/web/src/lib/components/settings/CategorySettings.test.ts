// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CategorySettings from "./CategorySettings.svelte";

const { apiMock, notifyMock, authStateMock, ApiErrorMock } = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    constructor(
      message: string,
      readonly status: number,
      readonly detail: unknown = null,
    ) {
      super(message);
    }
  }
  return {
    apiMock: vi.fn(),
    notifyMock: vi.fn(),
    authStateMock: { status: "authenticated", session: { role: "admin" } },
    ApiErrorMock,
  };
});

vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: ApiErrorMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({
  authState: {
    subscribe: (subscriber: (value: unknown) => void) => {
      subscriber(authStateMock);
      return () => undefined;
    },
  },
}));

const tools = {
  id: "category-tools",
  parent_id: null,
  stable_key: "tools",
  display_name: "Tools",
  full_path: ["Tools"],
  revision: 2,
  sort_order: 0,
  archived_at: null,
  origin: "user",
  governance_state: "governed",
};

const handTools = {
  ...tools,
  id: "category-hand-tools",
  parent_id: tools.id,
  stable_key: "hand-tools",
  display_name: "Hand tools",
  full_path: ["Tools", "Hand tools"],
  sort_order: 0,
};

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
  authStateMock.status = "authenticated";
  authStateMock.session.role = "admin";
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/metadata/categories?include_archived=true") return [tools];
    throw new Error(`Unexpected API request: ${path}`);
  });
});

afterEach(() => cleanup());

describe("Category management", () => {
  it.each(["session change", "unmount"])(
    "drops a late tree error after %s",
    async (change) => {
      let rejectRead: (error: Error) => void = () => undefined;
      apiMock.mockImplementation(async (path: string) => {
        if (path === "/metadata/categories?include_archived=true")
          return new Promise((_resolve, reject) => {
            rejectRead = reject;
          });
        if (path === "/metadata/category-packs") return [];
        throw new Error(`Unexpected API request: ${path}`);
      });
      const component = render(CategorySettings);
      await waitFor(() =>
        expect(apiMock).toHaveBeenCalledWith(
          "/metadata/categories?include_archived=true",
        ),
      );
      if (change === "unmount") component.unmount();
      else authStateMock.status = "anonymous";
      rejectRead(new Error("Old session tree failure"));
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(notifyMock).not.toHaveBeenCalled();
    },
  );

  it("reports a failed post-import tree read and retries only that read", async () => {
    let categoryReads = 0;
    const pack = {
      key: "household",
      display_name: "Household",
      description: "Optional categories",
      manifest_revision: "1",
      manifest_digest: "a".repeat(64),
      category_count: 1,
      installation: null,
    };
    const entry = {
      stable_key: "pack-cleaning",
      display_name: "Cleaning",
      category_id: "cleaning",
      parent_stable_key: null,
      parent_id: null,
      path: ["Cleaning"],
      action: "create",
      reason: null,
      remediation: null,
    };
    const preview = {
      ...pack,
      entries: [entry],
      conflicts: [],
      can_import: true,
      installed: false,
    };
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/metadata/categories?include_archived=true") {
        if (++categoryReads === 2) throw new Error("Tree unavailable");
        return categoryReads === 1
          ? [tools]
          : [
              tools,
              {
                ...tools,
                id: "cleaning",
                stable_key: "pack-cleaning",
                display_name: "Cleaning",
                full_path: ["Cleaning"],
              },
            ];
      }
      if (path === "/metadata/category-packs") return [pack];
      if (path.endsWith("/preview")) return preview;
      if (path.endsWith("/import"))
        return {
          ...preview,
          installed: true,
          entries: [{ ...entry, action: "noop" }],
          outcome: "imported",
          created_category_ids: ["cleaning"],
          reused_category_ids: [],
          noop_category_ids: [],
          installation: {},
        };
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(CategorySettings);
    await screen.findByText("Tools");
    await fireEvent.click(
      await screen.findByRole("button", {
        name: "Preview Household Category pack",
      }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Import pack" }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm import" }),
    );
    const retry = await screen.findByRole("button", {
      name: "Refresh Category tree",
    });
    await waitFor(() => expect(retry).toHaveProperty("disabled", false));
    await fireEvent.click(retry);
    await waitFor(() => expect(categoryReads).toBe(3));
    expect(
      apiMock.mock.calls.filter(([path]) => path.endsWith("/import")),
    ).toHaveLength(1);
    expect(
      screen.queryByRole("button", { name: "Refresh Category tree" }),
    ).toBeNull();
    expect(screen.getAllByText("Cleaning")).toHaveLength(2);
  });

  it("shows a failed first load as an error with Retry, not as an empty tree", async () => {
    let fail = true;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/metadata/categories?include_archived=true") {
        if (fail) throw new Error("Server unavailable");
        return [tools];
      }
      if (path === "/metadata/category-packs") return [];
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(CategorySettings);

    await screen.findByText("Could not load Categories.");
    expect(screen.getByText("Server unavailable")).toBeTruthy();
    expect(
      screen.queryByText("No Categories have been defined yet."),
    ).toBeNull();

    fail = false;
    await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText(tools.display_name);
    expect(screen.queryByText("Could not load Categories.")).toBeNull();
  });

  it("keeps the tree on screen when a refresh fails", async () => {
    let fail = false;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/metadata/categories?include_archived=true") {
        if (fail) throw new Error("Server unavailable");
        return [tools];
      }
      if (path === "/metadata/category-packs") return [];
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(CategorySettings);
    await screen.findByText(tools.display_name);

    fail = true;
    // Archiving reloads the tree afterwards; make that reload fail.
    vi.spyOn(window, "confirm").mockReturnValue(true);
    apiMock.mockImplementationOnce(async () => ({ ...tools }));
    await fireEvent.click(screen.getByRole("button", { name: "Archive" }));

    await screen.findByText(
      "Could not load Categories. What you see may be out of date.",
    );
    expect(screen.getByText(tools.display_name)).toBeTruthy();
    vi.restoreAllMocks();
  });

  it("opens the Add editor as an accessible modal and closes with Escape", async () => {
    render(CategorySettings);

    await fireEvent.click(await screen.findByRole("button", { name: "Add" }));

    const dialog = screen.getByRole("dialog", { name: "Add Category" });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(screen.getByLabelText("Display name")).toBeTruthy();

    await fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Add Category" })).toBeNull();
  });

  it("expands branches while leaving leaf nodes without toggles", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/metadata/categories?include_archived=true")
        return [tools, handTools];
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(CategorySettings);

    expect(await screen.findByText("Hand tools")).toBeTruthy();
    const collapse = screen.getByRole("button", { name: "Collapse Tools" });
    expect(collapse.getAttribute("aria-expanded")).toBe("true");
    expect(
      screen.queryByRole("button", { name: "Expand Hand tools" }),
    ).toBeNull();

    await fireEvent.click(collapse);
    const expand = screen.getByRole("button", { name: "Expand Tools" });
    expect(screen.queryByText("Hand tools")).toBeNull();
    expect(expand.getAttribute("aria-expanded")).toBe("false");

    await fireEvent.click(expand);
    expect(screen.getByText("Hand tools")).toBeTruthy();
  });

  it("creates a governed Category with an operation identity", async () => {
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/metadata/categories?include_archived=true") return [];
        if (path === "/metadata/categories" && options?.method === "POST") {
          return {
            ...tools,
            id: "category-new",
            stable_key: "workshop",
            display_name: "Workshop",
            full_path: ["Workshop"],
          };
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(CategorySettings);

    await fireEvent.click(await screen.findByRole("button", { name: "Add" }));
    await fireEvent.input(screen.getByLabelText("Display name"), {
      target: { value: "Workshop" },
    });
    await fireEvent.input(screen.getByLabelText("Stable key"), {
      target: { value: "workshop" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Create Category" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/metadata/categories",
        expect.objectContaining({
          method: "POST",
          headers: { "Idempotency-Key": expect.any(String) },
          json: expect.objectContaining({
            stable_key: "workshop",
            display_name: "Workshop",
            operation_id: expect.any(String),
          }),
        }),
      ),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add Category" })).toBeNull(),
    );
  });

  it("keeps members read-only", async () => {
    authStateMock.session.role = "member";
    render(CategorySettings);

    expect(await screen.findByText("Tools")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain(
      "only workspace owners and admins",
    );
    expect(screen.queryByRole("button", { name: "Add" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  });

  it("reloads descendant paths after a parent rename", async () => {
    const child = handTools;
    const renamedTools = {
      ...tools,
      display_name: "Workshop tools",
      full_path: ["Workshop tools"],
      revision: 3,
    };
    const renamedChild = {
      ...child,
      full_path: ["Workshop tools", "Hand tools"],
    };
    let renamed = false;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/metadata/categories?include_archived=true") {
          return renamed ? [renamedTools, renamedChild] : [tools, child];
        }
        if (
          path === `/metadata/categories/${tools.id}` &&
          options?.method === "PATCH"
        ) {
          renamed = true;
          return renamedTools;
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(CategorySettings);

    await fireEvent.click(
      (await screen.findAllByRole("button", { name: "Edit" }))[0],
    );
    await fireEvent.input(screen.getByLabelText("Display name"), {
      target: { value: "Workshop tools" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save Category" }),
    );

    expect(screen.getByTitle("Workshop tools / Hand tools")).toBeTruthy();
    expect(screen.queryByTitle("Tools / Hand tools")).toBeNull();
  });

  it.each([
    ["3", 3],
    ["", null],
  ])("saves the order among siblings %j as %j", async (entered, expected) => {
    const sent: unknown[] = [];
    apiMock.mockImplementation(
      async (
        path: string,
        options?: { method?: string; json?: { sort_order?: unknown } },
      ) => {
        if (path === "/metadata/categories?include_archived=true")
          return [tools];
        if (
          path === `/metadata/categories/${tools.id}` &&
          options?.method === "PATCH"
        ) {
          sent.push(options.json?.sort_order);
          return { ...tools, revision: 3 };
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(CategorySettings);

    await fireEvent.click(
      (await screen.findAllByRole("button", { name: "Edit" }))[0],
    );
    await fireEvent.input(screen.getByLabelText("Order among siblings"), {
      target: { value: entered },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save Category" }),
    );

    await waitFor(() => expect(sent).toEqual([expected]));
    expect(notifyMock).not.toHaveBeenCalledWith(expect.anything(), "error");
  });

  it("reloads after a lifecycle conflict", async () => {
    let calls = 0;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/metadata/categories?include_archived=true")
          return [tools];
        if (path.endsWith("/archive") && options?.method === "POST") {
          calls += 1;
          throw new ApiErrorMock("changed", 409);
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(CategorySettings);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Archive" }),
    );
    await waitFor(() => expect(calls).toBe(1));
    expect(
      apiMock.mock.calls.filter(
        ([path]) => path === "/metadata/categories?include_archived=true",
      ).length,
    ).toBe(2);
    expect(notifyMock).toHaveBeenCalledWith(
      expect.stringContaining("changed elsewhere"),
      "warning",
    );
    vi.restoreAllMocks();
  });
});
