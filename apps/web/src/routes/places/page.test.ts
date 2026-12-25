// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PlacesPage from "./+page.svelte";

const { apiMock, notifyMock, ApiErrorMock } = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    constructor(
      message: string,
      readonly status: number,
      readonly detail: unknown,
    ) {
      super(message);
    }
  }
  return { apiMock: vi.fn(), notifyMock: vi.fn(), ApiErrorMock };
});

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: ApiErrorMock,
  mediaUrl: (id: string, variant: string) =>
    `/api/v1/media/assets/${id}?variant=${variant}`,
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", async () => {
  const { readable } = await import("svelte/store");
  return {
    authState: readable({
      status: "authenticated",
      session: { role: "owner" },
    }),
  };
});

const tree = { nodes: [], roots: [] };
type ManagedTestKind = {
  id: string;
  key: string;
  display_name: string;
  icon: string | null;
  suggests_children: boolean;
  label_by_default: boolean;
  usually_portable: boolean;
  is_structural: boolean;
  is_system: boolean;
  version: number;
  archived_at: string | null;
};

const systemPlace: ManagedTestKind = {
  id: "type-place",
  key: "place",
  display_name: "Place",
  icon: "map-pin",
  suggests_children: true,
  label_by_default: false,
  usually_portable: false,
  is_structural: true,
  is_system: true,
  version: 1,
  archived_at: null,
};

function activeKind(value: ManagedTestKind) {
  return {
    id: value.id,
    key: value.key,
    display_name: value.display_name,
    icon: value.icon,
    suggests_children: value.suggests_children,
    label_by_default: value.label_by_default,
    usually_portable: value.usually_portable,
    is_structural: value.is_structural,
  };
}

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
});

afterEach(() => cleanup());

describe("place covers", () => {
  it("shows a place's cover photo in the tree and keeps the icon elsewhere", async () => {
    const node = (id: string, name: string, cover: string | null) => ({
      id,
      parent_id: null,
      name,
      kind: activeKind(systemPlace),
      record_state: "ready",
      version: 1,
      direct_child_count: 0,
      representative_media_id: cover,
    });
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/locations/tree")
        return {
          nodes: [
            node("place-box", "Garage box", "media-outside"),
            node("place-shelf", "Shelf", null),
          ],
          roots: ["place-box", "place-shelf"],
        };
      if (path === "/nodes/kinds") return [activeKind(systemPlace)];
      if (path === "/nodes/kinds/manage") return [systemPlace];
      if (path === "/collections") return [];
      throw new Error(`Unexpected API request: ${path}`);
    });

    render(PlacesPage);

    const box = await screen.findByRole("link", { name: /Garage box/ });
    expect(box.querySelector("img")?.getAttribute("src")).toBe(
      "/api/v1/media/assets/media-outside?variant=thumbnail",
    );
    const shelf = screen.getByRole("link", { name: /Shelf/ });
    expect(shelf.querySelector("img")).toBeNull();
  });
});

describe("workspace place types", () => {
  it("loads API-provided place types and renders an unknown icon safely", async () => {
    const custom = {
      ...systemPlace,
      id: "type-tool-rack",
      key: "tool-rack",
      display_name: "Tool rack",
      icon: "future-icon-name",
      is_system: false,
      version: 2,
    };
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/locations/tree") return tree;
      if (path === "/nodes/kinds")
        return [activeKind(systemPlace), activeKind(custom)];
      throw new Error(`Unexpected API request: ${path}`);
    });

    render(PlacesPage);

    const customButton = await screen.findByRole("button", {
      name: /Tool rack/,
    });
    expect(customButton.querySelector(".lucide-box")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Manage place types" }),
    ).toBeTruthy();
  });

  it("creates, edits, archives, and restores a custom type through versioned endpoints", async () => {
    let active: Array<ReturnType<typeof activeKind>> = [
      activeKind(systemPlace),
    ];
    let managed: ManagedTestKind[] = [systemPlace];
    apiMock.mockImplementation(
      async (
        path: string,
        options?: { method?: string; json?: Record<string, unknown> },
      ) => {
        if (path === "/locations/tree") return tree;
        if (path === "/nodes/kinds" && !options) return active;
        if (path === "/nodes/kinds/manage") return managed;
        if (path === "/nodes/kinds" && options?.method === "POST") {
          const created: ManagedTestKind = {
            ...systemPlace,
            id: "type-field-crate",
            key: String(options.json?.stable_key),
            display_name: String(options.json?.display_name),
            icon: options.json?.icon as string | null,
            is_system: false,
            version: 1,
          };
          managed = [...managed, created];
          active = [...active, activeKind(created)];
          return created;
        }
        if (
          path === "/nodes/kinds/type-field-crate" &&
          options?.method === "PATCH"
        ) {
          const current = managed.find(
            (candidate) => candidate.id === "type-field-crate",
          );
          if (!current) throw new Error("Missing custom type");
          const updated = {
            ...current,
            display_name: String(options.json?.display_name),
            version: 2,
          };
          managed = [managed[0]!, updated];
          active = [active[0]!, activeKind(updated)];
          return updated;
        }
        if (path === "/nodes/kinds/type-field-crate/archive") {
          const current = managed.find(
            (candidate) => candidate.id === "type-field-crate",
          );
          if (!current) throw new Error("Missing custom type");
          const archived = {
            ...current,
            archived_at: "2026-08-12T10:00:00Z",
            version: 3,
          };
          managed = [managed[0]!, archived];
          active = [active[0]!];
          return archived;
        }
        if (path === "/nodes/kinds/type-field-crate/restore") {
          const current = managed.find(
            (candidate) => candidate.id === "type-field-crate",
          );
          if (!current) throw new Error("Missing custom type");
          const restored = { ...current, archived_at: null, version: 4 };
          managed = [managed[0]!, restored];
          active = [active[0]!, activeKind(restored)];
          return restored;
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );

    render(PlacesPage);
    await screen.findByRole("button", { name: "Manage place types" });
    await fireEvent.click(
      screen.getByRole("button", { name: "Manage place types" }),
    );
    await screen.findByRole("heading", { name: "Manage place types" });
    await fireEvent.click(screen.getByRole("button", { name: "Add type" }));
    await fireEvent.input(screen.getByLabelText("Display name"), {
      target: { value: "Field crate" },
    });
    await fireEvent.input(screen.getByLabelText("Canonical key"), {
      target: { value: "field-crate" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Create type" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/kinds",
        expect.objectContaining({
          method: "POST",
          json: expect.objectContaining({ stable_key: "field-crate" }),
        }),
      ),
    );

    await fireEvent.click(
      screen.getByRole("button", { name: "Edit Field crate" }),
    );
    await fireEvent.input(screen.getByLabelText("Display name"), {
      target: { value: "Field crate and kit" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/kinds/type-field-crate",
        expect.objectContaining({
          method: "PATCH",
          json: expect.objectContaining({ expected_version: 1 }),
        }),
      ),
    );

    await fireEvent.click(
      screen.getByRole("button", { name: "Archive Field crate and kit" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/kinds/type-field-crate/archive",
        expect.objectContaining({ json: { expected_version: 2 } }),
      ),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Restore Field crate and kit" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/kinds/type-field-crate/restore",
        expect.objectContaining({ json: { expected_version: 3 } }),
      ),
    );
  });

  it("offers accessible collection management with lifecycle, member count, and catalogue filtering", async () => {
    const collection: {
      id: string;
      display_name: string;
      normalized_name: string;
      revision: number;
      archived_at: string | null;
      created_at: string;
      updated_at: string;
      member_count: number;
    } = {
      id: "collection-tools",
      display_name: "Field kit",
      normalized_name: "field kit",
      revision: 1,
      archived_at: null,
      created_at: "2026-08-21T10:00:00Z",
      updated_at: "2026-08-21T10:00:00Z",
      member_count: 3,
    };
    let current: typeof collection = collection;
    apiMock.mockImplementation(
      async (
        path: string,
        options?: { method?: string; json?: Record<string, unknown> },
      ) => {
        if (path === "/locations/tree") return tree;
        if (path === "/nodes/kinds") return [activeKind(systemPlace)];
        if (path === "/collections?include_archived=true" && !options)
          return [current];
        if (path === "/collections" && options?.method === "POST")
          return current;
        if (path === `/collections/${current.id}/archive`) {
          current = {
            ...current,
            archived_at: "2026-08-21T11:00:00Z",
            revision: 2,
          };
          return current;
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );

    render(PlacesPage);
    await fireEvent.click(screen.getByRole("tab", { name: "Collections" }));
    expect(
      await screen.findByRole("heading", { name: "Your collections" }),
    ).toBeTruthy();
    expect(screen.getByText("Field kit")).toBeTruthy();
    expect(screen.getByText(/3 retained links/)).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Browse" }).getAttribute("href"),
    ).toBe("/catalogue?collection_id=collection-tools");

    await fireEvent.click(
      screen.getByRole("button", { name: "Archive Field kit" }),
    );
    await waitFor(() =>
      expect(screen.getByText(/History only ·/)).toBeTruthy(),
    );
    expect(screen.queryByRole("link", { name: "Browse" })).toBeNull();
    expect(screen.getAllByText("History only").length).toBeGreaterThan(0);
    expect(apiMock).toHaveBeenCalledWith(
      "/collections/collection-tools/archive",
      expect.objectContaining({
        method: "POST",
        json: expect.objectContaining({ expected_revision: 1 }),
      }),
    );
  });

  it("refreshes a stale collection revision on rename conflict while retaining the typed draft", async () => {
    let current = {
      id: "collection-tools",
      display_name: "Field kit",
      normalized_name: "field kit",
      revision: 1,
      archived_at: null,
      created_at: "2026-08-21T10:00:00Z",
      updated_at: "2026-08-21T10:00:00Z",
      member_count: 3,
    };
    let patchAttempts = 0;
    apiMock.mockImplementation(
      async (
        path: string,
        options?: { method?: string; json?: Record<string, unknown> },
      ) => {
        if (path === "/locations/tree") return tree;
        if (path === "/nodes/kinds") return [activeKind(systemPlace)];
        if (path === "/collections?include_archived=true") return [current];
        if (
          path === "/collections/collection-tools" &&
          options?.method === "PATCH"
        ) {
          patchAttempts += 1;
          if (patchAttempts === 1) {
            current = {
              ...current,
              display_name: "Renamed by another client",
              revision: 2,
            };
            throw new ApiErrorMock("stale revision", 409, {});
          }
          current = {
            ...current,
            display_name: String(options.json?.display_name),
            revision: 3,
          };
          return current;
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );

    render(PlacesPage);
    await fireEvent.click(screen.getByRole("tab", { name: "Collections" }));
    await screen.findByRole("heading", { name: "Your collections" });
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit Field kit" }),
    );
    await fireEvent.input(screen.getByLabelText("Name"), {
      target: { value: "Field kit draft" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save name" }));

    expect((await screen.findByRole("alert")).textContent).toMatch(
      /latest version is loaded/i,
    );
    expect(screen.getByLabelText("Name")).toHaveProperty(
      "value",
      "Field kit draft",
    );
    expect(apiMock).toHaveBeenCalledWith(
      "/collections/collection-tools",
      expect.objectContaining({
        json: expect.objectContaining({ expected_revision: 1 }),
      }),
    );

    await fireEvent.click(screen.getByRole("button", { name: "Save name" }));
    await waitFor(() => expect(patchAttempts).toBe(2));
    expect(apiMock).toHaveBeenLastCalledWith(
      "/collections/collection-tools",
      expect.objectContaining({
        json: expect.objectContaining({
          expected_revision: 2,
          display_name: "Field kit draft",
        }),
      }),
    );
  });
});

describe("Places write and read lifetime", () => {
  it("serializes place submissions, locks captured inputs and makes teardown completion inert", async () => {
    let finish!: (value: unknown) => void;
    apiMock.mockImplementation(
      (path: string, options?: { method?: string }) => {
        if (path === "/locations/tree") return Promise.resolve(tree);
        if (path === "/nodes/kinds")
          return Promise.resolve([activeKind(systemPlace)]);
        if (path === "/nodes" && options?.method === "POST")
          return new Promise((resolve) => {
            finish = resolve;
          });
        throw new Error(path);
      },
    );
    const view = render(PlacesPage);
    await screen.findByRole("button", { name: /^Place/ });
    await fireEvent.click(screen.getByRole("button", { name: "Add a place" }));
    await fireEvent.input(screen.getByLabelText("Name"), {
      target: { value: "  Garage  " },
    });
    const form = screen.getByLabelText("Name").closest("form")!;
    await fireEvent.submit(form);
    await fireEvent.submit(form);
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/nodes"),
    ).toHaveLength(1);
    expect(screen.getByLabelText("Name")).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveProperty(
      "disabled",
      true,
    );
    const request = apiMock.mock.calls.find(([path]) => path === "/nodes")?.[1];
    expect(request.json.provisional_name).toBe("Garage");
    expect(request.headers["Idempotency-Key"]).toBe(request.json.operation_id);
    view.unmount();
    finish({ id: "place-created" });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(notifyMock).not.toHaveBeenCalled();
    // Tree, kinds and code settings on mount, then the single create.
    expect(apiMock).toHaveBeenCalledTimes(4);
  });

  it("retains creation identity for an unchanged draft after an ambiguous failure", async () => {
    let writes = 0;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/locations/tree") return tree;
        if (path === "/nodes/kinds") return [activeKind(systemPlace)];
        if (path === "/nodes" && options?.method === "POST") {
          if (++writes === 1) throw new Error("Response lost");
          return { id: "place-created" };
        }
        throw new Error(path);
      },
    );
    render(PlacesPage);
    await screen.findByRole("button", { name: /^Place/ });
    await fireEvent.click(screen.getByRole("button", { name: "Add a place" }));
    await fireEvent.input(screen.getByLabelText("Name"), {
      target: { value: "Garage" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Create place" }));
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("Response lost", "danger"),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Create place" }));
    await waitFor(() => expect(writes).toBe(2));
    const calls = apiMock.mock.calls.filter(([path]) => path === "/nodes");
    expect(calls[1]).toEqual(calls[0]);
  });

  it("does not let an older collection list overwrite a completed archive", async () => {
    const collection = {
      id: "kit",
      display_name: "Kit",
      normalized_name: "kit",
      revision: 1,
      archived_at: null,
      created_at: "today",
      updated_at: "today",
      member_count: 2,
    };
    let loads = 0;
    let finish!: (value: unknown) => void;
    apiMock.mockImplementation((path: string) => {
      if (path === "/locations/tree") return Promise.resolve(tree);
      if (path === "/nodes/kinds")
        return Promise.resolve([activeKind(systemPlace)]);
      if (path === "/collections?include_archived=true") {
        if (++loads === 1) return Promise.resolve([collection]);
        return new Promise((resolve) => {
          finish = resolve;
        });
      }
      if (path === "/collections/kit/archive")
        return Promise.resolve({
          ...collection,
          revision: 2,
          archived_at: "today",
        });
      throw new Error(path);
    });
    render(PlacesPage);
    await fireEvent.click(screen.getByRole("tab", { name: "Collections" }));
    await screen.findByRole("button", { name: "Archive Kit" });
    await fireEvent.click(screen.getByRole("tab", { name: "Collections" }));
    await fireEvent.click(screen.getByRole("button", { name: "Archive Kit" }));
    await screen.findByRole("button", { name: "Restore Kit" });
    finish([collection]);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByRole("button", { name: "Restore Kit" })).toBeTruthy();
  });

  it("keeps the type draft but refreshes its version after a concurrent edit", async () => {
    const custom = {
      ...systemPlace,
      id: "custom",
      key: "rack",
      display_name: "Rack",
      is_system: false,
    };
    let attempts = 0;
    apiMock.mockImplementation(
      async (
        path: string,
        options?: { method?: string; json?: Record<string, unknown> },
      ) => {
        if (path === "/locations/tree") return tree;
        if (path === "/nodes/kinds")
          return [activeKind(systemPlace), activeKind(custom)];
        if (path === "/nodes/kinds/manage")
          return [systemPlace, { ...custom, version: attempts ? 2 : 1 }];
        if (path === "/nodes/kinds/custom" && options?.method === "PATCH") {
          if (++attempts === 1)
            throw new ApiErrorMock("Version conflict", 409, {});
          return {
            ...custom,
            version: 3,
            display_name: options.json?.display_name,
          };
        }
        throw new Error(path);
      },
    );
    render(PlacesPage);
    await screen.findByRole("button", {
      name: /^Rack/,
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Manage place types" }),
    );
    await screen.findByRole("button", { name: "Edit Rack" });
    await fireEvent.click(screen.getByRole("button", { name: "Edit Rack" }));
    await fireEvent.input(screen.getByLabelText("Display name"), {
      target: { value: "Draft rack" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        expect.stringContaining("Review your draft"),
        "warning",
      ),
    );
    expect(screen.getByLabelText("Display name")).toHaveProperty(
      "value",
      "Draft rack",
    );
    await fireEvent.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() => expect(attempts).toBe(2));
    expect(apiMock).toHaveBeenCalledWith(
      "/nodes/kinds/custom",
      expect.objectContaining({
        json: expect.objectContaining({
          expected_version: 2,
          display_name: "Draft rack",
        }),
      }),
    );
  });
});

describe("Places record codes", () => {
  const item = {
    id: "type-item",
    key: "item",
    display_name: "Item",
    icon: "shapes",
    suggests_children: false,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
  };
  const codedTree = {
    roots: ["home"],
    nodes: [
      {
        id: "home",
        parent_id: null,
        name: "Home",
        kind: activeKind(systemPlace),
        record_state: "ready",
        version: 1,
        direct_child_count: 1,
        holds_items: false,
        is_container: true,
        code: "1",
      },
      {
        id: "backpack",
        parent_id: "home",
        name: "Backpack",
        kind: item,
        record_state: "ready",
        version: 2,
        direct_child_count: 0,
        holds_items: true,
        is_container: true,
        code: "container_1",
      },
    ],
  };

  function mockPlaces(
    settings: unknown,
    command?: (body: Record<string, unknown>) => unknown,
  ) {
    apiMock.mockImplementation(
      async (
        path: string,
        options?: { method?: string; json?: Record<string, unknown> },
      ) => {
        if (path === "/locations/tree") return codedTree;
        if (path === "/nodes/kinds") return [activeKind(systemPlace)];
        if (path === "/catalogue/code-settings") {
          if (settings instanceof Error) throw settings;
          return settings;
        }
        if (path === "/catalogue/commands" && command)
          return command(options!.json!);
        if (path === "/nodes" && options?.method === "POST")
          return { id: "created" };
        throw new Error(path);
      },
    );
  }

  it("shows codes on rows and promoted records with their own kind icon", async () => {
    mockPlaces({
      default_style: "number",
      auto_assign_containers: true,
      version: 1,
    });
    render(PlacesPage);
    const backpack = await screen.findByRole("link", { name: /Backpack/ });
    expect(backpack.textContent).toContain("#container_1");
    expect(backpack.querySelector(".lucide-shapes")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Home/ }).textContent).toContain(
      "#1",
    );
  });

  it("describes an empty code as automatic or none, following the workspace setting", async () => {
    mockPlaces({
      default_style: "number",
      auto_assign_containers: false,
      version: 1,
    });
    const view = render(PlacesPage);
    await screen.findByRole("link", { name: /Backpack/ });
    await fireEvent.click(screen.getByRole("button", { name: "Add a place" }));
    expect(screen.getByLabelText(/^Code/).getAttribute("placeholder")).toBe(
      "None",
    );
    expect(
      screen.getByRole("combobox", { name: "Inside" }).textContent,
    ).toContain("Backpack #container_1");
    view.unmount();

    mockPlaces(new Error("Settings unavailable"));
    render(PlacesPage);
    await screen.findByRole("link", { name: /Backpack/ });
    await fireEvent.click(screen.getByRole("button", { name: "Add a place" }));
    expect(screen.getByLabelText(/^Code/).getAttribute("placeholder")).toBe(
      "Automatic",
    );
  });

  it("creates a place with a chosen code through one command and reports a substitution", async () => {
    mockPlaces(
      { default_style: "number", auto_assign_containers: true, version: 1 },
      () => ({
        operation_id: "operation",
        dry_run: false,
        applied: true,
        results: [
          {
            index: 0,
            op: "create",
            node_id: "created",
            changed: true,
            summary: "Created 'Blue box'",
            code: "12_2",
          },
        ],
        nodes: [],
      }),
    );
    render(PlacesPage);
    await screen.findByRole("link", { name: /Backpack/ });
    await fireEvent.click(
      screen.getByRole("button", { name: "Add inside Backpack" }),
    );
    await fireEvent.input(screen.getByLabelText("Name"), {
      target: { value: "Blue box" },
    });
    await fireEvent.input(screen.getByLabelText(/^Code/), {
      target: { value: " 12 " },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Create place" }));
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Blue box created. 12 was taken, so this place is 12_2.",
        "warning",
      ),
    );
    const batch = apiMock.mock.calls.find(
      ([path]) => path === "/catalogue/commands",
    )?.[1].json;
    expect(batch.commands).toEqual([
      {
        op: "create",
        id: expect.stringMatching(/^[0-9a-f-]{36}$/),
        name: "Blue box",
        kind: "place",
        parent: "backpack",
        code: "12",
        promote_parent: false,
      },
    ]);
    expect(apiMock.mock.calls.some(([path]) => path === "/nodes")).toBe(false);
  });
});
