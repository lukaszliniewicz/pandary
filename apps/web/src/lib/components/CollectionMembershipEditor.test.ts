// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CollectionMembershipEditor from "./CollectionMembershipEditor.svelte";
import CollectionMembershipHost from "./fixtures/CollectionMembershipHost.svelte";

const { apiMock, refreshMock, updatedMock, ApiErrorMock, uuidMock } =
  vi.hoisted(() => {
    class ApiErrorMock extends Error {
      constructor(
        message: string,
        readonly status: number,
        readonly detail: unknown,
      ) {
        super(message);
      }
    }
    return {
      apiMock: vi.fn(),
      refreshMock: vi.fn(),
      updatedMock: vi.fn(),
      ApiErrorMock,
      uuidMock: vi.fn(),
    };
  });

vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: ApiErrorMock }));
vi.mock("$lib/browserCrypto", () => ({ newUuid: uuidMock }));

const activeOne = {
  id: "collection-one",
  display_name: "One",
  normalized_name: "one",
  revision: 1,
  archived_at: null,
  created_at: "2026-08-21T10:00:00Z",
  updated_at: "2026-08-21T10:00:00Z",
  member_count: 1,
};
const activeTwo = {
  ...activeOne,
  id: "collection-two",
  display_name: "Two",
  normalized_name: "two",
  member_count: 2,
};
const archived = {
  id: "collection-old",
  display_name: "Old",
  normalized_name: "old",
  revision: 2,
  archived_at: "2026-08-20T10:00:00Z",
};

function detail(
  collections: Array<typeof activeOne | typeof archived>,
  version: number,
) {
  return { id: "node-1", collection_membership_version: version, collections };
}

beforeEach(() => {
  apiMock.mockReset();
  refreshMock.mockReset();
  updatedMock.mockReset();
  let sequence = 0;
  uuidMock.mockReset().mockImplementation(() => `operation-${++sequence}`);
});

afterEach(() => cleanup());

describe("CollectionMembershipEditor", () => {
  it("keeps active selections visible while exposing a collection load error and retry affordance", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/collections") throw new Error("Collections unavailable");
      throw new Error(`Unexpected API request: ${path}`);
    });

    render(CollectionMembershipEditor, {
      nodeId: "node-1",
      membershipVersion: 3,
      acceptedCollections: [activeOne],
    });

    expect((await screen.findByRole("alert")).textContent).toContain(
      "Collections unavailable",
    );
    expect(screen.getByRole("checkbox", { name: /One/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("saves an exact desired set with the independent membership version and preserves archived history", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/collections") return [activeOne, activeTwo];
      if (path === "/nodes/node-1/collections") {
        return {
          node_id: "node-1",
          collection_membership_version: 4,
          collections: [activeOne, activeTwo],
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });

    render(CollectionMembershipEditor, {
      nodeId: "node-1",
      membershipVersion: 3,
      acceptedCollections: [activeOne, archived],
      onupdated: updatedMock,
    });

    expect(await screen.findByText("Old")).toBeTruthy();
    expect(screen.getByText(/retained for history/)).toBeTruthy();
    await fireEvent.click(screen.getByRole("checkbox", { name: /Two/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/node-1/collections",
        expect.objectContaining({
          method: "PUT",
          json: {
            operation_id: "operation-1",
            expected_membership_version: 3,
            collection_ids: ["collection-one", "collection-two"],
          },
        }),
      ),
    );
    expect(updatedMock).toHaveBeenCalledWith(
      expect.objectContaining({ collection_membership_version: 4 }),
    );
  });

  it("refreshes server truth on conflict while retaining the draft for explicit review and retry", async () => {
    let attempts = 0;
    let collectionLoads = 0;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/collections") {
          collectionLoads += 1;
          return collectionLoads === 1 ? [activeOne, activeTwo] : [activeTwo];
        }
        if (path === "/nodes/node-1/collections" && options?.method === "PUT") {
          attempts += 1;
          if (attempts === 1) throw new ApiErrorMock("changed", 409, {});
          return {
            node_id: "node-1",
            collection_membership_version: 4,
            collections: [activeTwo],
          };
        }
        if (path === "/nodes/node-1") return detail([archived], 3);
        throw new Error(`Unexpected API request: ${path}`);
      },
    );

    render(CollectionMembershipEditor, {
      nodeId: "node-1",
      membershipVersion: 2,
      acceptedCollections: [activeOne],
      onserverrefresh: refreshMock,
    });

    await screen.findByText("One");
    await fireEvent.click(screen.getByRole("checkbox", { name: /Two/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );

    await waitFor(() =>
      expect(
        screen
          .getAllByRole("alert")
          .some((alert) => /changed elsewhere/i.test(alert.textContent ?? "")),
      ).toBe(true),
    );
    expect(refreshMock).toHaveBeenCalledWith(
      expect.objectContaining({ collection_membership_version: 3 }),
    );
    expect(screen.getByRole("checkbox", { name: /Two/ })).toHaveProperty(
      "checked",
      true,
    );
    expect(collectionLoads).toBe(2);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Remove unavailable selections/ }),
      ).toHaveProperty("disabled", false),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: /Remove unavailable selections/ }),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Save collections/ }),
      ).toHaveProperty("disabled", false),
    );

    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(5));
    const putCalls = apiMock.mock.calls.filter(
      ([path, options]) =>
        path === "/nodes/node-1/collections" && options?.method === "PUT",
    );
    expect(putCalls).toHaveLength(2);
    expect(putCalls[1]?.[1]).toEqual(
      expect.objectContaining({
        json: expect.objectContaining({
          expected_membership_version: 3,
          collection_ids: ["collection-two"],
        }),
      }),
    );
  });

  it("refreshes active collections after a rejected assignment without silently resetting the draft", async () => {
    let collectionLoads = 0;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/collections") {
          collectionLoads += 1;
          return collectionLoads === 1 ? [activeOne, activeTwo] : [activeTwo];
        }
        if (path === "/nodes/node-1/collections" && options?.method === "PUT") {
          throw new ApiErrorMock("Collection is archived", 422, {});
        }
        if (path === "/nodes/node-1") return detail([archived], 4);
        throw new Error(`Unexpected API request: ${path}`);
      },
    );

    render(CollectionMembershipEditor, {
      nodeId: "node-1",
      membershipVersion: 3,
      acceptedCollections: [activeOne],
    });

    await screen.findByText("One");
    await fireEvent.click(screen.getByRole("checkbox", { name: /Two/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );

    await waitFor(() =>
      expect(
        screen
          .getAllByRole("alert")
          .some((alert) =>
            /review the draft before retrying/i.test(alert.textContent ?? ""),
          ),
      ).toBe(true),
    );
    expect(screen.getByRole("checkbox", { name: /Two/ })).toHaveProperty(
      "checked",
      true,
    );
    expect(
      screen.getByRole("button", { name: /Remove unavailable selections/ }),
    ).toBeTruthy();
    expect(collectionLoads).toBe(2);
  });
});

describe("membership write lifetime", () => {
  it("locks the draft during a pending write and ignores a completion after teardown", async () => {
    let finish!: (value: unknown) => void;
    apiMock.mockImplementation((path: string) => {
      if (path === "/collections")
        return Promise.resolve([activeOne, activeTwo]);
      if (path === "/nodes/node-1/collections")
        return new Promise((resolve) => {
          finish = resolve;
        });
      throw new Error(`Unexpected request ${path}`);
    });
    const view = render(CollectionMembershipEditor, {
      nodeId: "node-1",
      acceptedCollections: [activeOne],
      onupdated: updatedMock,
    });
    await screen.findByRole("checkbox", { name: /Two/ });
    await fireEvent.click(screen.getByRole("checkbox", { name: /Two/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );
    await waitFor(() =>
      expect(screen.getByRole("checkbox", { name: /Two/ })).toHaveProperty(
        "disabled",
        true,
      ),
    );
    view.unmount();
    finish({
      node_id: "node-1",
      collection_membership_version: 2,
      collections: [activeOne, activeTwo],
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(updatedMock).not.toHaveBeenCalled();
  });
});

describe("membership recovery scope", () => {
  it("replays unchanged ambiguous writes with the exact body and key", async () => {
    let attempts = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/collections") return [activeOne, activeTwo];
      if (path.endsWith("/collections")) {
        if (++attempts === 1) throw new Error("Response lost");
        return {
          node_id: "node-1",
          collection_membership_version: 4,
          collections: [activeTwo],
        };
      }
      throw new Error(path);
    });
    render(CollectionMembershipEditor, {
      nodeId: "node-1",
      membershipVersion: 3,
      acceptedCollections: [activeOne],
    });
    await screen.findByRole("checkbox", { name: /Two/ });
    await fireEvent.click(screen.getByRole("checkbox", { name: /One/ }));
    await fireEvent.click(screen.getByRole("checkbox", { name: /Two/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );
    await screen.findByText("Response lost");
    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );
    await waitFor(() => expect(attempts).toBe(2));
    const writes = apiMock.mock.calls.filter(
      ([path]) => path === "/nodes/node-1/collections",
    );
    expect(writes[1]).toEqual(writes[0]);
    expect(writes[1]?.[1].headers["Idempotency-Key"]).toBe(
      writes[1]?.[1].json.operation_id,
    );
  });

  it("ignores a pending old-node completion when the editor receives a new identity", async () => {
    let finish!: (value: unknown) => void;
    apiMock.mockImplementation((path: string) => {
      if (path === "/collections")
        return Promise.resolve([activeOne, activeTwo]);
      if (path === "/nodes/node-1/collections")
        return new Promise((resolve) => {
          finish = resolve;
        });
      throw new Error(path);
    });
    const view = render(CollectionMembershipEditor, {
      nodeId: "node-1",
      acceptedCollections: [activeOne],
      onupdated: updatedMock,
    });
    await screen.findByRole("checkbox", { name: /Two/ });
    await fireEvent.click(screen.getByRole("checkbox", { name: /Two/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );
    await view.rerender({
      nodeId: "node-2",
      membershipVersion: 7,
      acceptedCollections: [activeTwo],
      onupdated: updatedMock,
    });
    finish({
      node_id: "node-1",
      collection_membership_version: 2,
      collections: [activeOne, activeTwo],
    });
    await waitFor(() =>
      expect(screen.getByText("Membership version 7")).toBeTruthy(),
    );
    expect(screen.getByRole("checkbox", { name: /One/ })).toHaveProperty(
      "checked",
      false,
    );
    expect(updatedMock).not.toHaveBeenCalled();
  });

  it("keeps a committed result after a callback failure without invoking conflict recovery", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/collections") return [activeOne, activeTwo];
      if (path === "/nodes/node-1/collections")
        return {
          node_id: "node-1",
          collection_membership_version: 2,
          collections: [activeTwo],
        };
      throw new Error(path);
    });
    updatedMock.mockRejectedValue(
      new ApiErrorMock("Subscriber failed", 409, {}),
    );
    render(CollectionMembershipEditor, {
      nodeId: "node-1",
      acceptedCollections: [activeOne],
      onupdated: updatedMock,
    });
    await screen.findByRole("checkbox", { name: /Two/ });
    await fireEvent.click(screen.getByRole("checkbox", { name: /One/ }));
    await fireEvent.click(screen.getByRole("checkbox", { name: /Two/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );
    await screen.findByText(/Collections saved, but the view could not update/);
    expect(
      screen.getByRole("button", { name: /Save collections/ }),
    ).toHaveProperty("disabled", true);
    expect(apiMock.mock.calls.map(([path]) => path)).not.toContain(
      "/nodes/node-1",
    );
  });

  it("allows explicitly removing the last accepted collection after the active-list load fails", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/collections") throw new Error("List unavailable");
      return {
        node_id: "node-1",
        collection_membership_version: 2,
        collections: [],
      };
    });
    render(CollectionMembershipEditor, {
      nodeId: "node-1",
      acceptedCollections: [activeOne],
    });
    await screen.findByRole("checkbox", { name: /One/ });
    await fireEvent.click(screen.getByRole("checkbox", { name: /One/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: /Save collections/ }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/node-1/collections",
        expect.objectContaining({
          json: expect.objectContaining({ collection_ids: [] }),
        }),
      ),
    );
  });
});

it("retains the draft and conflict when a parent replaces the record with the same node identity", async () => {
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/collections") return [activeOne, activeTwo];
    if (path === "/nodes/node-1/collections")
      throw new ApiErrorMock("Changed elsewhere", 409, {});
    if (path === "/nodes/node-1") return detail([activeOne, archived], 6);
    throw new Error(path);
  });
  render(CollectionMembershipHost, {
    initialCollections: [activeOne, archived],
  });
  await screen.findByRole("checkbox", { name: /Two/ });
  await fireEvent.click(screen.getByRole("checkbox", { name: /One/ }));
  await fireEvent.click(screen.getByRole("checkbox", { name: /Two/ }));
  await fireEvent.click(
    screen.getByRole("button", { name: /Save collections/ }),
  );
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: /Save collections/ }),
    ).toHaveProperty("disabled", false),
  );
  expect(
    screen.getByText("This item’s collections changed elsewhere."),
  ).toBeTruthy();
  expect(screen.getByRole("checkbox", { name: /Two/ })).toHaveProperty(
    "checked",
    true,
  );
  expect(screen.getByRole("checkbox", { name: /One/ })).toHaveProperty(
    "checked",
    false,
  );
  expect(screen.getByText("Membership version 6")).toBeTruthy();
});
