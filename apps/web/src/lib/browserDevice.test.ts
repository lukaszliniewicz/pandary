import { get } from "svelte/store";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const STORAGE_KEY = "pandary.browser-device-id";

function storage(initial: string | null, unavailable = false) {
  let value = initial;
  return {
    getItem: vi.fn((key: string) => {
      if (unavailable) throw new Error("storage unavailable");
      return key === STORAGE_KEY ? value : null;
    }),
    setItem: vi.fn((key: string, next: string) => {
      if (unavailable) throw new Error("storage unavailable");
      if (key === STORAGE_KEY) value = next;
    }),
    readValue: () => value,
  };
}

async function browserDeviceModule() {
  vi.resetModules();
  return await import("./browserDevice");
}

beforeEach(() => {
  vi.unstubAllGlobals();
});

afterEach(() => {
  vi.doUnmock("$lib/api/client");
  vi.resetModules();
  vi.unstubAllGlobals();
});

describe("browser installation device", () => {
  it("keeps its stored request ID across account and workspace-scoped session IDs", async () => {
    vi.resetModules();
    const browserStorage = storage("installation-x");
    vi.stubGlobal("localStorage", browserStorage);
    const apiMock = vi.fn();
    vi.doMock("$lib/api/client", () => ({
      api: apiMock,
      ApiError: class ApiError extends Error {
        constructor(
          message: string,
          readonly status: number,
          readonly detail: unknown,
        ) {
          super(message);
        }
      },
    }));

    const account = (id: string) => ({
      id,
      email: `${id}@example.test`,
      display_name: id,
      must_change_password: false,
    });
    const workspace = (id: string) => ({
      id,
      name: id,
      slug: id,
    });
    const authResponse = (
      accountId: string,
      workspaceId: string,
      deviceId: string,
    ) => ({
      account: account(accountId),
      workspace: workspace(workspaceId),
      device_id: deviceId,
      expires_at: "2026-10-06T00:00:00Z",
      refresh_expires_at: null,
      role: "owner" as const,
      csrf_token: null,
      access_token: null,
      refresh_token: null,
      token_type: null,
    });
    const session = (
      accountId: string,
      workspaceId: string,
      deviceId: string,
    ) => ({
      account_id: accountId,
      workspace_id: workspaceId,
      session_id: `session-${workspaceId}`,
      device_id: deviceId,
      role: "owner" as const,
      client_kind: "web" as const,
      expires_at: "2026-10-06T00:00:00Z",
      account: account(accountId),
      workspace: workspace(workspaceId),
    });
    const responses = [
      ["/auth/login", authResponse("account-a", "workspace-a", "post-login-a")],
      ["/auth/me", session("account-a", "workspace-a", "me-login-a")],
      [
        "/auth/switch-workspace",
        authResponse("account-a", "workspace-a2", "post-switch-a2"),
      ],
      ["/auth/me", session("account-a", "workspace-a2", "me-switch-a2")],
      ["/auth/login", authResponse("account-b", "workspace-b", "post-login-b")],
      ["/auth/me", session("account-b", "workspace-b", "me-login-b")],
    ] as const;
    let responseIndex = 0;
    apiMock.mockImplementation((path: string) => {
      const next = responses[responseIndex++];
      if (!next || next[0] !== path) {
        throw new Error(`Unexpected API route or exhausted response: ${path}`);
      }
      return Promise.resolve(next[1]);
    });

    const { browserDevice } = await import("./browserDevice");
    const { authState, login, switchWorkspace } = await import("./stores/auth");

    await login("owner@example.test", "owner-password");
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: { account_id: "account-a", device_id: "me-login-a" },
    });
    expect(browserDevice().id).toBe("installation-x");

    await switchWorkspace("workspace-a2");
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: {
        workspace_id: "workspace-a2",
        device_id: "me-switch-a2",
      },
    });
    expect(browserDevice().id).toBe("installation-x");

    await login("member@example.test", "member-password");
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: { account_id: "account-b", device_id: "me-login-b" },
    });
    expect(browserDevice().id).toBe("installation-x");

    const loginRequests = apiMock.mock.calls.filter(
      ([path]) => path === "/auth/login",
    );
    expect(
      loginRequests.map(([, options]) => options?.json?.device?.id),
    ).toEqual(["installation-x", "installation-x"]);
    expect(apiMock.mock.calls.map(([path]) => path)).toEqual([
      "/auth/login",
      "/auth/me",
      "/auth/switch-workspace",
      "/auth/me",
      "/auth/login",
      "/auth/me",
    ]);
    expect(browserStorage.readValue()).toBe("installation-x");
    expect(browserStorage.setItem).not.toHaveBeenCalled();
  });

  it("keeps the in-memory installation hint stable when storage is unavailable", async () => {
    const browserStorage = storage(null, true);
    vi.stubGlobal("localStorage", browserStorage);
    const { browserDevice } = await browserDeviceModule();

    const installationHint = browserDevice().id;

    expect(browserDevice().id).toBe(installationHint);
  });
});
