// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  CategoryPack,
  CategoryPackImportResult,
  CategoryPackPreview,
} from "$lib/api/types";
import CategoryPackSettings from "./CategoryPackSettings.svelte";

const {
  apiMock,
  authStateMock,
  authSubscribeMock,
  newUuidMock,
  notifyMock,
  setAuthStateMock,
  ApiErrorMock,
} = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    constructor(
      message: string,
      readonly status: number,
      readonly detail: unknown = null,
    ) {
      super(message);
    }
  }
  const subscribers = new Set<(value: unknown) => void>();
  const authStateMock: {
    status: string;
    session: Record<string, unknown>;
  } = {
    status: "authenticated",
    session: { role: "admin" },
  };
  const authSubscribeMock = vi.fn((subscriber: (value: unknown) => void) => {
    subscribers.add(subscriber);
    subscriber(authStateMock);
    return () => subscribers.delete(subscriber);
  });
  const setAuthStateMock = vi.fn(
    (next: { status: string; session: Record<string, unknown> }) => {
      authStateMock.status = next.status;
      authStateMock.session = next.session;
      for (const subscriber of subscribers) subscriber(authStateMock);
    },
  );
  return {
    apiMock: vi.fn(),
    authStateMock,
    authSubscribeMock,
    newUuidMock: vi.fn(() => "operation-1"),
    notifyMock: vi.fn(),
    setAuthStateMock,
    ApiErrorMock,
  };
});

vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: ApiErrorMock }));
vi.mock("$lib/browserCrypto", () => ({ newUuid: newUuidMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({
  authState: { subscribe: authSubscribeMock },
}));

const pack: CategoryPack = {
  key: "household",
  display_name: "Household",
  description: "Useful everyday household categories.",
  manifest_revision: "1",
  manifest_digest: "a".repeat(64),
  category_count: 2,
  installation: null,
};

function preview(
  overrides: Partial<CategoryPackPreview> = {},
): CategoryPackPreview {
  return {
    key: pack.key,
    display_name: pack.display_name,
    description: pack.description,
    manifest_revision: pack.manifest_revision,
    manifest_digest: pack.manifest_digest,
    can_import: true,
    installed: false,
    entries: [
      {
        stable_key: "pack-household-cleaning",
        display_name: "Cleaning",
        category_id: "category-cleaning",
        parent_stable_key: null,
        parent_id: null,
        path: ["Cleaning"],
        action: "create",
        reason: null,
        remediation: null,
      },
      {
        stable_key: "pack-household-storage",
        display_name: "Storage",
        category_id: "category-storage",
        parent_stable_key: null,
        parent_id: null,
        path: ["Storage"],
        action: "reuse",
        reason: "An equivalent governed Category already exists.",
        remediation: null,
      },
    ],
    conflicts: [],
    ...overrides,
  };
}

function importResult(
  overrides: Partial<CategoryPackImportResult> = {},
): CategoryPackImportResult {
  return {
    ...preview(),
    installed: true,
    outcome: "imported",
    created_category_ids: ["category-cleaning"],
    reused_category_ids: ["category-storage"],
    noop_category_ids: [],
    installation: {
      manifest_revision: pack.manifest_revision,
      manifest_digest: pack.manifest_digest,
      ledger_revision: 1,
      installed_at: "2026-08-21T12:00:00Z",
      updated_at: "2026-08-21T12:00:00Z",
      last_operation_id: "operation-1",
    },
    ...overrides,
  };
}

function sessionFor(
  accountId: string,
  workspaceId: string,
  sessionId: string,
  deviceId: string,
): Record<string, unknown> {
  return {
    account_id: accountId,
    workspace_id: workspaceId,
    session_id: sessionId,
    device_id: deviceId,
    role: "admin",
  };
}

beforeEach(() => {
  apiMock.mockReset();
  authSubscribeMock.mockClear();
  newUuidMock.mockReset().mockReturnValue("operation-1");
  notifyMock.mockReset();
  authStateMock.status = "authenticated";
  authStateMock.session = sessionFor(
    "account-a",
    "workspace-a",
    "session-a",
    "device-a",
  );
  setAuthStateMock.mockClear();
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/metadata/category-packs") return [pack];
    if (path.endsWith("/preview")) return preview();
    throw new Error(`Unexpected API request: ${path}`);
  });
});

afterEach(() => cleanup());

async function openPreview(): Promise<void> {
  await fireEvent.click(
    await screen.findByRole("button", {
      name: "Preview Household Category pack",
    }),
  );
  await screen.findByText("Cleaning");
}

async function confirmImport(): Promise<void> {
  await fireEvent.click(screen.getByRole("button", { name: "Import pack" }));
  await fireEvent.click(screen.getByRole("button", { name: "Confirm import" }));
}

describe("Category pack management", () => {
  it.each([
    ["lost response", new TypeError("Network response lost")],
    ["server error", new ApiErrorMock("Server response unavailable", 500)],
    ["request timeout", new ApiErrorMock("Request timed out", 408)],
  ])(
    "retains the exact import intent after %s and an unchanged preview refresh",
    async (_name, failure) => {
      let imports = 0;
      apiMock.mockImplementation(async (path: string) => {
        if (path === "/metadata/category-packs") return [pack];
        if (path.endsWith("/preview")) return preview();
        if (path.endsWith("/import")) {
          if (++imports === 1) throw failure;
          return importResult();
        }
        throw new Error(`Unexpected API request: ${path}`);
      });
      render(CategoryPackSettings);
      await openPreview();
      await confirmImport();
      await screen.findByRole("button", { name: "Try import again" });
      expect(screen.getByText(/Could not confirm the import/)).toBeTruthy();
      await fireEvent.click(
        screen.getByRole("button", {
          name: "Refresh current Category pack preview",
        }),
      );
      await screen.findByText("Cleaning");
      await confirmImport();
      await waitFor(() => expect(notifyMock).toHaveBeenCalledTimes(1));
      const writes = apiMock.mock.calls.filter(([path]) =>
        path.endsWith("/import"),
      );
      expect(writes).toHaveLength(2);
      expect(writes[1]).toEqual(writes[0]);
      expect(writes[1][1].json).toBe(writes[0][1].json);
      expect(newUuidMock).toHaveBeenCalledTimes(1);
    },
  );

  it.each(["manifest", "session", "closed preview", "rejected request"])(
    "abandons an old import intent after a changed %s",
    async (change) => {
      let imports = 0;
      let currentPreview = preview();
      newUuidMock
        .mockReturnValueOnce("operation-1")
        .mockReturnValueOnce("operation-2");
      apiMock.mockImplementation(async (path: string) => {
        if (path === "/metadata/category-packs") return [pack];
        if (path.endsWith("/preview")) return currentPreview;
        if (path.endsWith("/import")) {
          if (++imports === 1)
            throw change === "rejected request"
              ? new ApiErrorMock("Invalid request", 422)
              : new TypeError("Response lost");
          return importResult();
        }
        throw new Error(`Unexpected API request: ${path}`);
      });
      render(CategoryPackSettings);
      await openPreview();
      await confirmImport();
      await screen.findByRole("button", { name: "Try import again" });
      if (change === "manifest") {
        currentPreview = preview({
          manifest_revision: "2",
          manifest_digest: "b".repeat(64),
        });
        await fireEvent.click(
          screen.getByRole("button", {
            name: "Refresh current Category pack preview",
          }),
        );
        await screen.findByText(/Manifest revision 2 ·/);
      } else if (change === "session") {
        setAuthStateMock({
          status: "authenticated",
          session: sessionFor(
            "account-b",
            "workspace-b",
            "session-b",
            "device-b",
          ),
        });
        await waitFor(() => expect(screen.queryByText("Cleaning")).toBeNull());
        await openPreview();
      } else if (change === "closed preview") {
        await fireEvent.click(
          screen.getByRole("button", { name: "Close Category pack preview" }),
        );
        await openPreview();
      }
      await confirmImport();
      await waitFor(() => expect(notifyMock).toHaveBeenCalledTimes(1));
      const writes = apiMock.mock.calls.filter(([path]) =>
        path.endsWith("/import"),
      );
      expect(writes[1][1].headers).toEqual({
        "Idempotency-Key": "operation-2",
      });
      expect(writes[1][1].json).toEqual({
        manifest_revision: currentPreview.manifest_revision,
        manifest_digest: currentPreview.manifest_digest,
        operation_id: "operation-2",
      });
    },
  );

  it("recovers a committed import by refreshing the tree without another write", async () => {
    const refreshCategories = vi
      .fn()
      .mockRejectedValueOnce(new Error("Tree unavailable"))
      .mockResolvedValue(undefined);
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/metadata/category-packs") return [pack];
      if (path.endsWith("/preview")) return preview();
      if (path.endsWith("/import")) return importResult();
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(CategoryPackSettings, {
      props: { onCategoriesChanged: refreshCategories },
    });
    await openPreview();
    await confirmImport();
    const recover = await screen.findByRole("button", {
      name: "Refresh Category tree",
    });
    expect(
      screen.queryByRole("button", { name: "Try import again" }),
    ).toBeNull();
    const previewRefresh = screen.getByRole("button", {
      name: "Refresh current Category pack preview",
    });
    expect(previewRefresh).toHaveProperty("disabled", true);
    const readsBefore = apiMock.mock.calls.length;
    previewRefresh.click();
    expect(apiMock).toHaveBeenCalledTimes(readsBefore);
    expect(
      screen.getByRole("button", { name: "Refresh Category tree" }),
    ).toBeTruthy();

    expect(screen.getByRole("button", { name: "Import pack" })).toHaveProperty(
      "disabled",
      true,
    );
    await waitFor(() => expect(recover).toHaveProperty("disabled", false));
    await fireEvent.click(recover);
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Refresh Category tree" }),
      ).toBeNull(),
    );
    expect(refreshCategories).toHaveBeenCalledTimes(2);
    expect(
      apiMock.mock.calls.filter(([path]) => path.endsWith("/import")),
    ).toHaveLength(1);
  });

  it("blocks duplicate writes and drops a pending response after unmount", async () => {
    let resolveImport: (result: CategoryPackImportResult) => void = () =>
      undefined;
    const refreshCategories = vi.fn();
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/metadata/category-packs") return [pack];
      if (path.endsWith("/preview")) return preview();
      if (path.endsWith("/import"))
        return new Promise<CategoryPackImportResult>((resolve) => {
          resolveImport = resolve;
        });
      throw new Error(`Unexpected API request: ${path}`);
    });
    const component = render(CategoryPackSettings, {
      props: { onCategoriesChanged: refreshCategories },
    });
    await openPreview();
    await fireEvent.click(screen.getByRole("button", { name: "Import pack" }));
    const confirm = screen.getByRole("button", { name: "Confirm import" });
    await fireEvent.click(confirm);
    await fireEvent.click(confirm);
    expect(
      screen.getByRole("button", { name: "Close Category pack preview" }),
    ).toHaveProperty("disabled", true);
    expect(
      screen.getByRole("button", {
        name: "Refresh current Category pack preview",
      }),
    ).toHaveProperty("disabled", true);
    expect(
      apiMock.mock.calls.filter(([path]) => path.endsWith("/import")),
    ).toHaveLength(1);
    const readsBefore = apiMock.mock.calls.length;
    component.unmount();
    resolveImport(importResult());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(refreshCategories).not.toHaveBeenCalled();
    expect(notifyMock).not.toHaveBeenCalled();
    expect(apiMock).toHaveBeenCalledTimes(readsBefore);
  });

  it("previews, confirms, and imports with the exact manifest and operation identity", async () => {
    const refreshCategories = vi.fn();
    apiMock.mockImplementation(
      async (
        path: string,
        options?: { method?: string; headers?: HeadersInit; json?: unknown },
      ) => {
        if (path === "/metadata/category-packs") return [pack];
        if (path.endsWith("/preview")) return preview();
        if (path.endsWith("/import") && options?.method === "POST")
          return importResult();
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(CategoryPackSettings, {
      props: { onCategoriesChanged: refreshCategories },
    });

    await fireEvent.click(
      await screen.findByRole("button", {
        name: "Preview Household Category pack",
      }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Import pack" }),
    );
    expect(
      screen.getByRole("alertdialog", { name: "Import 1 Categories?" })
        .textContent,
    ).toContain("Existing Categories will not be altered");
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm import" }),
    );

    await waitFor(() =>
      expect(
        apiMock.mock.calls.find(([path]) => path.endsWith("/import")),
      ).toBeTruthy(),
    );
    const importCall = apiMock.mock.calls.find(([path]) =>
      path.endsWith("/import"),
    );
    expect(importCall?.[0]).toBe("/metadata/category-packs/household/import");
    expect(importCall?.[1]).toEqual({
      method: "POST",
      headers: { "Idempotency-Key": "operation-1" },
      json: {
        manifest_revision: "1",
        manifest_digest: "a".repeat(64),
        operation_id: "operation-1",
      },
    });
    expect(refreshCategories).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Category pack imported. 1 Categories created.",
        "positive",
      ),
    );
  });

  it("does not call pack management endpoints for members", async () => {
    authStateMock.session.role = "member";
    render(CategoryPackSettings);

    expect(
      await screen.findByText(
        /only owners and admins can preview or install packs/,
      ),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Preview/ })).toBeNull();
    expect(apiMock).not.toHaveBeenCalled();
  });

  it("groups conflict details and disables import until remediation", async () => {
    const conflicting = preview({
      can_import: false,
      entries: [
        {
          ...preview().entries[0],
          action: "conflict",
          reason: "manifest_identity_changed",
          remediation: "Restore the pack Category's original name and parent.",
        },
      ],
      conflicts: [
        {
          stable_key: "pack-household-cleaning",
          reason: "manifest_identity_changed",
          remediation: "Restore the pack Category's original name and parent.",
        },
      ],
    });
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/metadata/category-packs") return [pack];
      if (path.endsWith("/preview")) return conflicting;
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(CategoryPackSettings);

    await fireEvent.click(
      await screen.findByRole("button", {
        name: "Preview Household Category pack",
      }),
    );
    expect(
      (
        await screen.findAllByText(
          "Restore the pack Category's original name and parent.",
        )
      ).length,
    ).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Import pack" })).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByText("Conflict")).toBeTruthy();
  });

  it("retains a clean preview after a 409 and offers an explicit refresh", async () => {
    let previewCalls = 0;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/metadata/category-packs") return [pack];
        if (path.endsWith("/preview")) {
          previewCalls += 1;
          return preview();
        }
        if (path.endsWith("/import") && options?.method === "POST") {
          throw new ApiErrorMock("changed", 409);
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(CategoryPackSettings);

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

    expect(
      await screen.findByText(/Refresh the preview, review the conflicts/),
    ).toBeTruthy();
    expect(screen.getByText("Cleaning")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Import pack" })).toHaveProperty(
      "disabled",
      true,
    );
    const callsBeforeRefresh = previewCalls;
    await fireEvent.click(
      screen.getByRole("button", {
        name: "Refresh current Category pack preview",
      }),
    );
    await waitFor(() => expect(previewCalls).toBe(callsBeforeRefresh + 1));
    expect(
      screen.queryByText(/Refresh the preview, review the conflicts/),
    ).toBeNull();
  });

  it("renders a repeated import as an honest no-op", async () => {
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/metadata/category-packs") {
          return [
            {
              ...pack,
              installation: {
                manifest_revision: "1",
                manifest_digest: pack.manifest_digest,
                ledger_revision: 1,
                installed_at: "2026-08-21T12:00:00Z",
                updated_at: "2026-08-21T12:00:00Z",
                last_operation_id: "operation-1",
              },
            },
          ];
        }
        if (path.endsWith("/preview"))
          return preview({
            installed: true,
            entries: [
              { ...preview().entries[0], action: "noop" },
              { ...preview().entries[1], action: "noop" },
            ],
          });
        if (path.endsWith("/import") && options?.method === "POST")
          return importResult({
            outcome: "noop",
            created_category_ids: [],
            reused_category_ids: [],
            noop_category_ids: ["category-cleaning", "category-storage"],
          });
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(CategoryPackSettings);

    await fireEvent.click(
      await screen.findByRole("button", {
        name: "Preview Household Category pack",
      }),
    );
    expect(await screen.findByText("Already present")).toBeTruthy();
    await fireEvent.click(
      await screen.findByRole("button", { name: "Import pack" }),
    );
    expect(screen.getByRole("alertdialog").textContent).toContain(
      "Import 0 Categories?",
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm import" }),
    );
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Category pack was already installed; nothing changed.",
        "positive",
      ),
    );
    expect(within(screen.getByRole("status")).getAllByText("0")).toHaveLength(
      2,
    );
  });

  it("drops late list, preview, and import responses across same-role identity changes", async () => {
    const packA = { ...pack, key: "alpha", display_name: "Alpha" };
    const packB = { ...pack, key: "beta", display_name: "Beta" };
    const previewA = preview({ key: "alpha", display_name: "Alpha" });
    let listCalls = 0;
    let previewCalls = 0;
    let resolveListA: ((value: CategoryPack[]) => void) | undefined;
    let resolvePreviewA: ((value: CategoryPackPreview) => void) | undefined;
    let resolveImportA: ((value: CategoryPackImportResult) => void) | undefined;
    let importStarted = false;

    authStateMock.session = sessionFor(
      "account-a",
      "workspace-a",
      "session-a",
      "device-a",
    );
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }): Promise<unknown> => {
        if (path === "/metadata/category-packs") {
          listCalls += 1;
          if (listCalls === 1) {
            return new Promise<CategoryPack[]>((resolve) => {
              resolveListA = resolve;
            });
          }
          return authStateMock.session.account_id === "account-a"
            ? [packA]
            : [packB];
        }
        if (path.endsWith("/preview")) {
          previewCalls += 1;
          if (path.includes("/alpha/") && previewCalls === 1) {
            return new Promise<CategoryPackPreview>((resolve) => {
              resolvePreviewA = resolve;
            });
          }
          return previewA;
        }
        if (path.endsWith("/import") && options?.method === "POST") {
          importStarted = true;
          return new Promise<CategoryPackImportResult>((resolve) => {
            resolveImportA = resolve;
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(CategoryPackSettings);

    await waitFor(() => expect(resolveListA).toBeTypeOf("function"));
    setAuthStateMock({
      status: "authenticated",
      session: sessionFor("account-b", "workspace-b", "session-b", "device-b"),
    });
    await screen.findByText("Beta");
    resolveListA?.([packA]);
    await waitFor(() => expect(screen.queryByText("Alpha")).toBeNull());

    setAuthStateMock({
      status: "authenticated",
      session: sessionFor("account-a", "workspace-a", "session-a", "device-a"),
    });
    await fireEvent.click(
      await screen.findByRole("button", {
        name: "Preview Alpha Category pack",
      }),
    );
    await waitFor(() => expect(resolvePreviewA).toBeTypeOf("function"));
    setAuthStateMock({
      status: "authenticated",
      session: sessionFor("account-b", "workspace-b", "session-b", "device-b"),
    });
    await screen.findByText("Beta");
    resolvePreviewA?.(previewA);
    await waitFor(() => expect(screen.queryByText("Alpha")).toBeNull());

    setAuthStateMock({
      status: "authenticated",
      session: sessionFor("account-a", "workspace-a", "session-a", "device-a"),
    });
    await fireEvent.click(
      await screen.findByRole("button", {
        name: "Preview Alpha Category pack",
      }),
    );
    await screen.findByRole("button", { name: "Import pack" });
    await fireEvent.click(screen.getByRole("button", { name: "Import pack" }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm import" }),
    );
    await waitFor(() => expect(importStarted).toBe(true));
    setAuthStateMock({
      status: "authenticated",
      session: sessionFor("account-b", "workspace-b", "session-b", "device-b"),
    });
    await screen.findByText("Beta");
    resolveImportA?.(importResult({ key: "alpha", display_name: "Alpha" }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByText("Alpha")).toBeNull();
    expect(notifyMock).not.toHaveBeenCalled();
  });
});
