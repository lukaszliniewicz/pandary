// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AttributeDefinition } from "$lib/api/types";
import {
  groupAttributeDefinitions,
  propertyDraftFor,
  propertyWriteRequest,
} from "$lib/attributeDefinitions";
import AttributeSettings from "./AttributeSettings.svelte";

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

const itemKind = {
  id: "kind-item",
  key: "item",
  display_name: "Thing",
  icon: null,
  suggests_children: false,
  label_by_default: true,
  usually_portable: true,
  is_structural: false,
};
const bookKind = {
  ...itemKind,
  id: "kind-book",
  key: "book",
  display_name: "Book",
};

const activeDefinition: AttributeDefinition = {
  id: "definition-r2",
  key: "battery_chemistry",
  revision: 2,
  display_name: "Battery chemistry",
  value_type: "enum",
  value_schema: { enum: ["Li-ion", "NiMH"] },
  facetable: true,
  searchable: true,
  display_priority: 80,
  search_weight: 1.5,
  applicable_kind_keys: ["item"],
  is_system: false,
  retired_at: null,
  mutation_pin_supported: true,
};
const retiredDefinition = {
  ...activeDefinition,
  id: "definition-r1",
  revision: 1,
  display_name: "Battery type",
  retired_at: "2026-08-13T10:00:00Z",
};

function installLoadMock(): void {
  apiMock.mockImplementation(async (path: string, options?: unknown) => {
    if (path === "/metadata/attribute-definitions/manage" && !options)
      return [activeDefinition, retiredDefinition];
    if (path === "/nodes/kinds" && !options) return [itemKind, bookKind];
    throw new Error(`Unexpected API request: ${path}`);
  });
}

beforeEach(() => {
  resetAuth();
  apiMock.mockReset();
  notifyMock.mockReset();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  installLoadMock();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("searchable property management", () => {
  it("groups revisions and explains active archetype scope", async () => {
    render(AttributeSettings);

    expect(await screen.findByText("Battery chemistry")).toBeTruthy();
    expect(screen.getByText(/Thing · revision 2 · searchable/)).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Edit as successor" }),
    ).toBeTruthy();

    await fireEvent.click(screen.getByText("Revision history"));
    expect(screen.getByText(/r1 · Battery type · retired/)).toBeTruthy();
  });

  it("creates a bounded choice property for selected archetypes", async () => {
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string; json?: unknown }) => {
        if (path === "/metadata/attribute-definitions/manage" && !options)
          return [];
        if (path === "/nodes/kinds" && !options) return [itemKind, bookKind];
        if (
          path === "/metadata/attribute-definitions" &&
          options?.method === "POST"
        )
          return activeDefinition;
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(AttributeSettings);

    await ready();
    await fireEvent.click(screen.getByRole("button", { name: "Add property" }));
    expect(
      screen.getByLabelText("Value type").classList.contains("select"),
    ).toBe(true);
    await fireEvent.input(screen.getByLabelText("Display name"), {
      target: { value: "Battery chemistry" },
    });
    await fireEvent.input(screen.getByLabelText("Canonical key"), {
      target: { value: "battery_chemistry" },
    });
    await fireEvent.change(screen.getByLabelText("Value type"), {
      target: { value: "enum" },
    });
    await fireEvent.input(screen.getByLabelText("Property choices"), {
      target: { value: "Li-ion\nNiMH" },
    });
    await fireEvent.click(screen.getByRole("checkbox", { name: "Thing" }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Create property" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/metadata/attribute-definitions", {
        method: "POST",
        json: expect.objectContaining({
          stable_key: "battery_chemistry",
          value_type: "enum",
          value_schema: { enum: ["Li-ion", "NiMH"] },
          applicable_kind_keys: ["item"],
        }),
      }),
    );
  });

  it("creates a successor without exposing mutable key or type", async () => {
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string; json?: unknown }) => {
        if (path === "/metadata/attribute-definitions/manage" && !options)
          return [activeDefinition, retiredDefinition];
        if (path === "/nodes/kinds" && !options) return [itemKind, bookKind];
        if (
          path === "/metadata/attribute-definitions/definition-r2/revisions" &&
          options?.method === "POST"
        )
          return { ...activeDefinition, id: "definition-r3", revision: 3 };
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(AttributeSettings);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Edit as successor" }),
    );
    expect(
      screen.getByLabelText("Canonical key").hasAttribute("disabled"),
    ).toBe(true);
    expect(screen.getByLabelText("Value type").hasAttribute("disabled")).toBe(
      true,
    );
    await fireEvent.input(screen.getByLabelText("Display name"), {
      target: { value: "Battery cell chemistry" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Create successor" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/metadata/attribute-definitions/definition-r2/revisions",
        {
          method: "POST",
          json: expect.objectContaining({
            expected_revision: 2,
            display_name: "Battery cell chemistry",
          }),
        },
      ),
    );
  });

  it("confirms retirement and restores an exact historical revision", async () => {
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/metadata/attribute-definitions/manage" && !options)
          return [activeDefinition, retiredDefinition];
        if (path === "/nodes/kinds" && !options) return [itemKind, bookKind];
        if (path.endsWith("/retire") && options?.method === "POST")
          return { ...activeDefinition, retired_at: "now" };
        if (path.endsWith("/restore") && options?.method === "POST")
          return { ...retiredDefinition, retired_at: null };
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(AttributeSettings);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Retire Battery chemistry" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/metadata/attribute-definitions/definition-r2/retire",
        { method: "POST", json: { expected_revision: 2 } },
      ),
    );

    await screen.findByText("Battery chemistry");
    await fireEvent.click(screen.getByText("Revision history"));
    await fireEvent.click(
      screen.getAllByRole("button", { name: "Restore this revision" })[0],
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/metadata/attribute-definitions/definition-r1/restore",
        { method: "POST", json: { expected_revision: 1 } },
      ),
    );
  });
});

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
  return apiMock.mock.calls.filter(([, options]) => options?.method === "POST");
}
async function ready() {
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Add property" })).toHaveProperty(
      "disabled",
      false,
    ),
  );
}
async function openNew() {
  await ready();
  const trigger = screen.getByRole("button", { name: "Add property" });
  trigger.focus();
  await fireEvent.click(trigger);
  await fireEvent.input(screen.getByLabelText("Display name"), {
    target: { value: "New fact" },
  });
  await fireEvent.input(screen.getByLabelText("Canonical key"), {
    target: { value: "new_fact" },
  });
  await fireEvent.click(screen.getByRole("checkbox", { name: "Thing" }));
}
async function openSuccessor() {
  await ready();
  const trigger = screen.getByRole("button", { name: "Edit as successor" });
  trigger.focus();
  await fireEvent.click(trigger);
}

// Real payload semantics and immutable snapshots, independent of network timing.
describe("property definition helpers", () => {
  it("groups frozen input, sorts revisions, and chooses the highest active revision", () => {
    const newerRetired = { ...retiredDefinition, id: "r4", revision: 4 };
    const olderActive = { ...activeDefinition, id: "r1-active", revision: 1 };
    const other = {
      ...retiredDefinition,
      id: "other",
      key: "aardvark",
      display_name: "Zed",
    };
    const input = Object.freeze([
      Object.freeze(activeDefinition),
      Object.freeze(other),
      Object.freeze(newerRetired),
      Object.freeze(olderActive),
    ]);
    const groups = groupAttributeDefinitions(input);
    expect(groups.map((group) => group.key)).toEqual([
      "aardvark",
      "battery_chemistry",
    ]);
    expect(groups[1].revisions.map((revision) => revision.revision)).toEqual([
      4, 2, 1,
    ]);
    expect(groups[1].active?.id).toBe(activeDefinition.id);
    expect(groups[0].active).toBeNull();
    expect(input.map((revision) => revision.id)).toEqual([
      activeDefinition.id,
      "other",
      "r4",
      "r1-active",
    ]);
  });

  it("preserves numeric zeros, snapshots archetypes, and retains legacy schemas on revision", () => {
    const draft = propertyDraftFor({
      ...activeDefinition,
      value_type: "number",
      value_schema: { minimum: 0, maximum: 9, integer: true },
      search_weight: 0,
    });
    const request = propertyWriteRequest(draft, activeDefinition);
    draft.kindKeys.push("book");
    expect(request.json).toMatchObject({
      expected_revision: 2,
      value_schema: { minimum: 0, maximum: 9, integer: true },
      search_weight: 0,
      applicable_kind_keys: ["item"],
    });
    const legacy = {
      ...activeDefinition,
      value_type: "measurement" as const,
      value_schema: { units: ["kg"] },
    };
    const legacyRequest = propertyWriteRequest(
      propertyDraftFor(legacy),
      legacy,
    );
    expect(legacyRequest.json).not.toHaveProperty("value_schema");
    expect(legacyRequest.json).not.toHaveProperty("value_type");
    expect(legacyRequest.path).toContain("definition-r2/revisions");
  });
});

describe("property settings request lifetime and recovery", () => {
  it("creates numeric bounds from actual number-input bindings, including zero", async () => {
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method === "POST"
        ? Promise.resolve({ ...activeDefinition, revision: 1 })
        : Promise.resolve(path === "/nodes/kinds" ? [itemKind] : []),
    );
    render(AttributeSettings);
    await openNew();
    await fireEvent.change(screen.getByLabelText("Value type"), {
      target: { value: "number" },
    });
    await fireEvent.input(screen.getByLabelText("Minimum"), {
      target: { value: "0" },
    });
    await fireEvent.input(screen.getByLabelText("Maximum"), {
      target: { value: "9" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Create property" }),
    );
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0][1].json.value_schema).toEqual({
      minimum: 0,
      maximum: 9,
      integer: false,
    });
  });

  it("locks a pending editor, snapshots the request and blocks duplicate submissions and close", async () => {
    const saveResult = pending<AttributeDefinition>();
    apiMock.mockImplementation(
      (path: string, options?: { method?: string }) => {
        if (options?.method === "POST") return saveResult.promise;
        return Promise.resolve(path === "/nodes/kinds" ? [itemKind] : []);
      },
    );
    render(AttributeSettings);
    await openNew();
    const form = screen.getByRole("dialog").querySelector("form")!;
    await fireEvent.submit(form);
    await fireEvent.submit(form);
    expect(writes()).toHaveLength(1);
    expect(writes()[0][1].json).toMatchObject({
      stable_key: "new_fact",
      display_name: "New fact",
      applicable_kind_keys: ["item"],
    });
    expect(screen.getByLabelText("Display name")).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveProperty(
      "disabled",
      true,
    );
    await fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeTruthy();
    saveResult.resolve({
      ...activeDefinition,
      display_name: "New fact",
      revision: 1,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("keeps an unknown create blocked after matching-key readback until an explicit review", async () => {
    let rows: AttributeDefinition[] = [];
    apiMock.mockImplementation(
      (path: string, options?: { method?: string }) => {
        if (options?.method === "POST") {
          rows = [
            {
              ...activeDefinition,
              id: "new-id",
              key: "new_fact",
              display_name: "New fact",
              revision: 1,
            },
          ];
          return Promise.reject(new TypeError("Response lost"));
        }
        return Promise.resolve(path === "/nodes/kinds" ? [itemKind] : rows);
      },
    );
    render(AttributeSettings);
    await openNew();
    await fireEvent.click(
      screen.getByRole("button", { name: "Create property" }),
    );
    expect(
      await screen.findByText(/Could not confirm the property change/),
    ).toBeTruthy();
    await fireEvent.submit(screen.getByRole("dialog").querySelector("form")!);
    expect(writes()).toHaveLength(1);
    await fireEvent.click(
      screen.getByRole("button", { name: "Refresh properties" }),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Refresh properties" }),
      ).toHaveProperty("disabled", false),
    );
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Create property" }),
    ).toHaveProperty("disabled", true);
    expect(screen.queryByRole("button", { name: "Finish review" })).toBeNull();
    await fireEvent.click(
      screen.getByRole("button", { name: "Close and review properties" }),
    );
    expect(screen.getByText("New fact")).toBeTruthy();
    expect(
      screen.getByText(/This does not confirm the earlier request/),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add property" })).toHaveProperty(
      "disabled",
      true,
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Finish review" }),
    );
    await ready();
    expect(writes()).toHaveLength(1);
    expect(notifyMock).not.toHaveBeenCalled();
  });

  for (const error of [
    new TypeError("Response lost"),
    new ApiErrorMock("Conflict", 409),
  ]) {
    it(`reopens a fresh successor after ${error instanceof ApiErrorMock ? "conflict" : "an uncertain write"}`, async () => {
      let rows = [activeDefinition, retiredDefinition];
      apiMock.mockImplementation(
        (path: string, options?: { method?: string }) => {
          if (options?.method === "POST") {
            if (writes().length === 1) {
              rows = [
                { ...activeDefinition, id: "r3", revision: 3 },
                { ...activeDefinition, retired_at: "now" },
                retiredDefinition,
              ];
              return Promise.reject(error);
            }
            return Promise.resolve({
              ...activeDefinition,
              id: "r4",
              revision: 4,
            });
          }
          return Promise.resolve(path === "/nodes/kinds" ? [itemKind] : rows);
        },
      );
      render(AttributeSettings);
      await openSuccessor();
      await fireEvent.click(
        screen.getByRole("button", { name: "Create successor" }),
      );
      await screen.findByText(/Refresh properties, close the editor/);
      expect(
        screen.getByRole("button", { name: "Create successor" }),
      ).toHaveProperty("disabled", true);
      await fireEvent.click(
        screen.getByRole("button", { name: "Close and review properties" }),
      );
      expect(
        screen.queryByRole("button", { name: "Finish review" }),
      ).toBeNull();
      await fireEvent.click(
        screen.getByRole("button", { name: "Refresh properties" }),
      );
      await fireEvent.click(
        await screen.findByRole("button", { name: "Finish review" }),
      );
      await openSuccessor();
      expect(
        screen.getByRole("heading", { name: "Create successor to r3" }),
      ).toBeTruthy();
      await fireEvent.click(
        screen.getByRole("button", { name: "Create successor" }),
      );
      await waitFor(() => expect(writes()).toHaveLength(2));
      expect(writes()[1]).toEqual([
        "/metadata/attribute-definitions/r3/revisions",
        {
          method: "POST",
          json: expect.objectContaining({ expected_revision: 3 }),
        },
      ]);
    });
  }

  for (const operation of ["create", "retire"] as const) {
    it(`separates a confirmed ${operation} from its failed list refresh`, async () => {
      let failRead = false;
      apiMock.mockImplementation(
        (path: string, options?: { method?: string }) => {
          if (options?.method === "POST") {
            failRead = true;
            return Promise.resolve({ ...activeDefinition, revision: 1 });
          }
          if (path === "/nodes/kinds") return Promise.resolve([itemKind]);
          return failRead
            ? Promise.reject(new Error("Managed list unavailable"))
            : Promise.resolve([activeDefinition]);
        },
      );
      render(AttributeSettings);
      if (operation === "create") {
        await openNew();
        await fireEvent.click(
          screen.getByRole("button", { name: "Create property" }),
        );
      } else {
        await ready();
        await fireEvent.click(
          screen.getByRole("button", { name: "Retire Battery chemistry" }),
        );
      }
      expect(
        await screen.findByText(/The property list could not be refreshed/),
      ).toBeTruthy();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(
        screen.getByRole("button", { name: "Add property" }),
      ).toHaveProperty("disabled", true);
      expect(writes()).toHaveLength(1);
      failRead = false;
      await fireEvent.click(
        screen.getByRole("button", { name: "Refresh properties" }),
      );
      await ready();
      expect(
        screen.queryByText(/The property list could not be refreshed/),
      ).toBeNull();
      expect(writes()).toHaveLength(1);
    });
  }

  it("keeps a rejected draft correctable and clears it on Escape with focus returned", async () => {
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method === "POST"
        ? Promise.reject(new ApiErrorMock("Invalid property", 422))
        : Promise.resolve(path === "/nodes/kinds" ? [itemKind] : []),
    );
    render(AttributeSettings);
    await openNew();
    await fireEvent.click(
      screen.getByRole("button", { name: "Create property" }),
    );
    await screen.findByText("Invalid property");
    expect(screen.getByLabelText("Display name")).toHaveProperty(
      "disabled",
      false,
    );
    await fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Add property" }),
      ),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Add property" }));
    expect(screen.getByLabelText("Display name")).toHaveProperty("value", "");
    expect(screen.getByRole("checkbox", { name: "Thing" })).toHaveProperty(
      "checked",
      false,
    );
  });

  it("serializes lifecycle actions and honors native confirmation cancellation", async () => {
    const result = pending<AttributeDefinition>();
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method === "POST"
        ? result.promise
        : Promise.resolve(
            path === "/nodes/kinds"
              ? [itemKind]
              : [activeDefinition, retiredDefinition],
          ),
    );
    render(AttributeSettings);
    await ready();
    const retire = screen.getByRole("button", {
      name: "Retire Battery chemistry",
    });
    vi.mocked(window.confirm).mockReturnValueOnce(false);
    await fireEvent.click(retire);
    expect(writes()).toHaveLength(0);
    await fireEvent.click(retire);
    await fireEvent.click(retire);
    expect(writes()).toHaveLength(1);
    expect(window.confirm).toHaveBeenCalledTimes(2);
    expect(
      screen.getByRole("button", { name: "Edit as successor" }),
    ).toHaveProperty("disabled", true);
    await fireEvent.click(screen.getByText("Revision history"));
    expect(
      screen.getByRole("button", { name: "Restore this revision" }),
    ).toHaveProperty("disabled", true);
    result.resolve({ ...activeDefinition, retired_at: "now" });
    await ready();
    expect(writes()).toHaveLength(1);
  });

  it("rejects a late list from a replaced workspace", async () => {
    const first = pending<AttributeDefinition[]>();
    let reads = 0;
    apiMock.mockImplementation((path: string) => {
      if (path === "/nodes/kinds") return Promise.resolve([itemKind]);
      reads += 1;
      return reads === 1
        ? first.promise
        : Promise.resolve([
            { ...activeDefinition, display_name: "Other workspace fact" },
          ]);
    });
    render(AttributeSettings);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(2));
    setSession({ workspace_id: "other" });
    await ready();
    first.resolve([activeDefinition]);
    await waitFor(() =>
      expect(screen.getByText("Other workspace fact")).toBeTruthy(),
    );
    expect(screen.queryByText("Battery chemistry")).toBeNull();
  });

  for (const scope of ["session", "unmount"] as const) {
    for (const outcome of ["resolve", "reject"] as const) {
      it(`ignores a late write ${outcome} after ${scope}`, async () => {
        const result = pending<AttributeDefinition>();
        apiMock.mockImplementation(
          (path: string, options?: { method?: string }) =>
            options?.method === "POST"
              ? result.promise
              : Promise.resolve(path === "/nodes/kinds" ? [itemKind] : []),
        );
        const view = render(AttributeSettings);
        await openNew();
        await fireEvent.click(
          screen.getByRole("button", { name: "Create property" }),
        );
        if (scope === "session") {
          setSession({ session_id: "replacement" });
          await ready();
          expect(screen.queryByRole("dialog")).toBeNull();
        } else view.unmount();
        const calls = apiMock.mock.calls.length;
        if (outcome === "resolve") result.resolve(activeDefinition);
        else result.reject(new Error("Late error"));
        await result.promise.catch(() => undefined);
        await new Promise<void>((resolve) => queueMicrotask(resolve));
        expect(apiMock).toHaveBeenCalledTimes(calls);
        expect(notifyMock).not.toHaveBeenCalled();
      });
    }
  }

  it("does not load property management for a member", async () => {
    setSession({ role: "member" });
    render(AttributeSettings);
    expect(
      screen.getByText(/available to workspace owners and administrators/),
    ).toBeTruthy();
    expect(apiMock).not.toHaveBeenCalled();
  });
});
