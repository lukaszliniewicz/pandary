import { get } from "svelte/store";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiMock, browserDeviceMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  browserDeviceMock: vi.fn(() => ({
    id: "test-browser",
    display_name: "Test browser",
    platform: "web" as const,
    app_version: "test",
    api_version: "v1",
  })),
}));

vi.mock("$lib/api/client", () => ({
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

vi.mock("$lib/browserDevice", () => ({
  browserDevice: browserDeviceMock,
}));

import { ApiError } from "$lib/api/client";
import type { AuthResponse, Session } from "$lib/api/types";
import {
  authState,
  bootstrap,
  changePassword,
  login,
  logout,
  refreshAuth,
  switchWorkspace,
} from "./auth";

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function sessionFor(
  workspaceId: string,
  workspaceName: string,
  deviceId: string = "test-browser",
): Session {
  const accountId = `account-${workspaceId}`;
  return {
    account_id: accountId,
    workspace_id: workspaceId,
    session_id: `session-${workspaceId}`,
    device_id: deviceId,
    role: "owner",
    client_kind: "web",
    expires_at: "2026-10-06T00:00:00Z",
    account: {
      id: accountId,
      email: `${workspaceId}@example.invalid`,
      display_name: `${workspaceName} test owner`,
      must_change_password: false,
    },
    workspace: {
      id: workspaceId,
      name: workspaceName,
      slug: workspaceId,
    },
  };
}

function authResponseFor(
  session: Session,
  deviceId = "test-browser",
): AuthResponse {
  return {
    account: session.account,
    workspace: session.workspace,
    device_id: deviceId,
    expires_at: session.expires_at,
    refresh_expires_at: null,
    role: session.role,
    csrf_token: null,
    access_token: null,
    refresh_token: null,
    token_type: null,
  };
}

function bootstrappedStatus(): Record<string, unknown> {
  return {
    bootstrapped: true,
    bootstrap_token_required: false,
    bootstrap_available: false,
    bootstrap_state: "bootstrapped",
    expires_at: null,
    installation_id: "test-installation",
    canonical_origin: "https://pandary.example.test",
  };
}

function availableStatus(): Record<string, unknown> {
  return {
    bootstrapped: false,
    bootstrap_token_required: true,
    bootstrap_available: true,
    bootstrap_state: "available",
    expires_at: "2026-10-06T00:00:00Z",
    installation_id: "test-installation",
    canonical_origin: "https://pandary.example.test",
  };
}

function unauthenticated(): ApiError {
  return new ApiError("Unauthenticated test session", 401, null);
}

function apiPaths(): string[] {
  return apiMock.mock.calls.map(([path]) => String(path));
}

beforeEach(() => {
  apiMock.mockReset();
  browserDeviceMock.mockReset();
  browserDeviceMock.mockReturnValue({
    id: "test-browser",
    display_name: "Test browser",
    platform: "web",
    app_version: "test",
    api_version: "v1",
  });
  authState.set({
    status: "loading",
    bootstrapped: null,
    bootstrapTokenRequired: null,
    bootstrapAvailable: null,
    bootstrapState: null,
    bootstrapExpiresAt: null,
    installationId: null,
    canonicalOrigin: null,
    session: null,
  });
});

describe("auth response ordering", () => {
  it("clears a superseded workspace replacement when the latest session POST fails", async () => {
    const sessionA = sessionFor("workspace-a", "Workspace A");
    const sessionB = sessionFor("workspace-b", "Workspace B");
    const switchingPost = deferred<AuthResponse>();
    const switchingStarted = deferred<void>();
    const denied = new ApiError("Wrong current password", 403, null);
    apiMock.mockResolvedValueOnce(sessionA);
    await refreshAuth();
    apiMock
      .mockImplementationOnce(() => {
        switchingStarted.resolve();
        return switchingPost.promise;
      })
      .mockRejectedValueOnce(denied);
    const switching = switchWorkspace(sessionB.workspace_id);
    await switchingStarted.promise;
    const passwordChange = changePassword("wrong-password", "new-password");
    // The switch succeeds on the server, but its following read has been
    // superseded by the queued password request, which then fails.
    switchingPost.resolve(authResponseFor(sessionB));
    await switching;
    await expect(passwordChange).rejects.toBe(denied);
    expect(get(authState)).toMatchObject({
      status: "anonymous",
      session: null,
    });
  });

  it("does not retain an old authenticated workspace when post-switch validation fails", async () => {
    const sessionA = sessionFor("workspace-a", "Workspace A");
    const sessionB = sessionFor("workspace-b", "Workspace B");
    const offline = new Error("Auth validation offline");
    apiMock.mockResolvedValueOnce(sessionA);
    await refreshAuth();
    apiMock
      .mockResolvedValueOnce(authResponseFor(sessionB))
      .mockRejectedValueOnce(offline);
    await expect(switchWorkspace(sessionB.workspace_id)).rejects.toBe(offline);
    expect(get(authState).status).not.toBe("authenticated");
  });

  it("hides the replaced workspace while switch confirmation is pending", async () => {
    const sessionA = sessionFor("workspace-a", "Workspace A");
    const sessionB = sessionFor("workspace-b", "Workspace B");
    const confirmation = deferred<Session>();
    const confirmationStarted = deferred<void>();
    apiMock.mockResolvedValueOnce(sessionA);
    await refreshAuth();
    apiMock
      .mockResolvedValueOnce(authResponseFor(sessionB))
      .mockImplementationOnce(() => {
        confirmationStarted.resolve();
        return confirmation.promise;
      });

    const switching = switchWorkspace(sessionB.workspace_id);
    await confirmationStarted.promise;
    expect(get(authState)).toMatchObject({ status: "loading", session: null });
    confirmation.resolve(sessionB);
    await switching;
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: { workspace_id: "workspace-b" },
    });
  });

  it("settles loading when a newer failing refresh supersedes switch confirmation", async () => {
    const sessionA = sessionFor("workspace-a", "Workspace A");
    const sessionB = sessionFor("workspace-b", "Workspace B");
    const confirmation = deferred<Session>();
    const confirmationStarted = deferred<void>();
    const offline = new Error("Newer validation offline");
    apiMock.mockResolvedValueOnce(sessionA);
    await refreshAuth();
    apiMock
      .mockResolvedValueOnce(authResponseFor(sessionB))
      .mockImplementationOnce(() => {
        confirmationStarted.resolve();
        return confirmation.promise;
      })
      .mockRejectedValueOnce(offline);

    const switching = switchWorkspace(sessionB.workspace_id);
    await confirmationStarted.promise;
    await expect(refreshAuth()).rejects.toBe(offline);
    expect(get(authState)).toMatchObject({
      status: "anonymous",
      session: null,
    });
    confirmation.resolve(sessionB);
    await switching;
    expect(get(authState)).toMatchObject({
      status: "anonymous",
      session: null,
    });
  });

  it("keeps the newer workspace when an older successful refresh finishes last", async () => {
    const sessionA = sessionFor("workspace-a", "Workspace A");
    const sessionB = sessionFor("workspace-b", "Workspace B");
    const pendingA = deferred<Session>();
    const pendingB = deferred<Session>();
    apiMock
      .mockReturnValueOnce(pendingA.promise)
      .mockReturnValueOnce(pendingB.promise);

    const refreshA = refreshAuth();
    const refreshB = refreshAuth();

    pendingB.resolve(sessionB);
    await refreshB;
    pendingA.resolve(sessionA);
    await refreshA;

    expect(apiMock).toHaveBeenNthCalledWith(1, "/auth/me");
    expect(apiMock).toHaveBeenNthCalledWith(2, "/auth/me");
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: { workspace_id: "workspace-b" },
    });
  });

  it("stays anonymous after logout when an older successful refresh finishes last", async () => {
    const sessionA = sessionFor("workspace-a", "Workspace A");
    const pendingA = deferred<Session>();
    apiMock
      .mockReturnValueOnce(pendingA.promise)
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(unauthenticated())
      .mockResolvedValueOnce(bootstrappedStatus());

    const refreshA = refreshAuth();
    await logout();

    expect(get(authState)).toMatchObject({
      status: "anonymous",
      bootstrapped: true,
      bootstrapState: "bootstrapped",
      session: null,
    });

    pendingA.resolve(sessionA);
    await refreshA;

    expect(apiMock).toHaveBeenNthCalledWith(1, "/auth/me");
    expect(apiMock).toHaveBeenNthCalledWith(2, "/auth/logout", {
      method: "POST",
    });
    expect(apiMock).toHaveBeenNthCalledWith(3, "/auth/me");
    expect(apiMock).toHaveBeenNthCalledWith(4, "/auth/status");
    expect(get(authState)).toMatchObject({
      status: "anonymous",
      session: null,
    });
  });

  it("keeps the logged-in workspace when an older pending status finishes last", async () => {
    const sessionB = sessionFor("workspace-b", "Workspace B");
    const pendingOldStatus = deferred<Record<string, unknown>>();
    const oldStatusStarted = deferred<void>();
    let authMeCalls = 0;

    apiMock.mockImplementation((path: string) => {
      if (path === "/auth/me") {
        authMeCalls += 1;
        return authMeCalls === 1
          ? Promise.reject(unauthenticated())
          : Promise.resolve(sessionB);
      }
      if (path === "/auth/status") {
        oldStatusStarted.resolve();
        return pendingOldStatus.promise;
      }
      if (path === "/auth/login") {
        return Promise.resolve(authResponseFor(sessionB));
      }
      throw new Error(`Unexpected API route in ordering repro: ${path}`);
    });

    const refreshA = refreshAuth();
    await oldStatusStarted.promise;
    await login("", "");

    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: { workspace_id: "workspace-b" },
    });

    pendingOldStatus.resolve(availableStatus());
    await refreshA;

    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: { workspace_id: "workspace-b" },
    });
  });
});

describe("auth ordering boundaries", () => {
  it("settles a stale read error without clearing newer authentication", async () => {
    const session = sessionFor(
      "workspace-new",
      "Workspace New",
      "published-session-device",
    );
    const staleRead = deferred<Session>();
    apiMock
      .mockReturnValueOnce(staleRead.promise)
      .mockResolvedValueOnce(authResponseFor(session, "device-new"))
      .mockResolvedValueOnce(session);

    const staleRefresh = refreshAuth();
    await login("new@example.invalid", "password");
    staleRead.reject(new Error("old auth read failed"));

    await expect(staleRefresh).resolves.toBeUndefined();
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: {
        workspace_id: "workspace-new",
        device_id: "published-session-device",
      },
    });
    expect(apiPaths()).toEqual(["/auth/me", "/auth/login", "/auth/me"]);
  });

  it("does not request capability status after a stale 401", async () => {
    const session = sessionFor("workspace-new", "Workspace New");
    const staleRead = deferred<Session>();
    apiMock
      .mockReturnValueOnce(staleRead.promise)
      .mockResolvedValueOnce(authResponseFor(session, "device-new"))
      .mockResolvedValueOnce(session);

    const staleRefresh = refreshAuth();
    await login("new@example.invalid", "password");
    staleRead.reject(unauthenticated());

    await expect(staleRefresh).resolves.toBeUndefined();
    expect(apiPaths()).toEqual(["/auth/me", "/auth/login", "/auth/me"]);
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: { workspace_id: "workspace-new" },
    });
  });

  it("orders session POSTs and lets only the latest login publish session state", async () => {
    const sessionA = sessionFor("workspace-a", "Workspace A");
    const sessionB = sessionFor(
      "workspace-b",
      "Workspace B",
      "published-workspace-b-device",
    );
    const firstPost = deferred<AuthResponse>();
    const firstPostStarted = deferred<void>();
    let loginCalls = 0;
    apiMock.mockImplementation((path: string) => {
      if (path === "/auth/login") {
        loginCalls += 1;
        if (loginCalls === 1) {
          firstPostStarted.resolve();
          return firstPost.promise;
        }
        return Promise.resolve(authResponseFor(sessionB, "device-b"));
      }
      if (path === "/auth/me") return Promise.resolve(sessionB);
      throw new Error(`Unexpected API route in ordering test: ${path}`);
    });

    const firstLogin = login("a@example.invalid", "password-a");
    const secondLogin = login("b@example.invalid", "password-b");
    await firstPostStarted.promise;

    expect(apiPaths()).toEqual(["/auth/login"]);
    expect(loginCalls).toBe(1);

    const firstResponse = authResponseFor(sessionA, "device-a");
    firstPost.resolve(firstResponse);
    const [firstResult, secondResult] = await Promise.all([
      firstLogin,
      secondLogin,
    ]);

    expect(firstResult).toEqual(firstResponse);
    expect(secondResult).toEqual(authResponseFor(sessionB, "device-b"));
    expect(apiPaths()).toEqual(["/auth/login", "/auth/login", "/auth/me"]);
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: {
        workspace_id: "workspace-b",
        device_id: "published-workspace-b-device",
      },
    });
  });

  it("allows a later session POST after an earlier POST fails", async () => {
    const session = sessionFor(
      "workspace-b",
      "Workspace B",
      "published-workspace-b-device",
    );
    const firstPost = deferred<AuthResponse>();
    const firstPostStarted = deferred<void>();
    const firstError = new ApiError("Invalid credentials", 401, null);
    let loginCalls = 0;
    apiMock.mockImplementation((path: string) => {
      if (path === "/auth/login") {
        loginCalls += 1;
        if (loginCalls === 1) {
          firstPostStarted.resolve();
          return firstPost.promise;
        }
        return Promise.resolve(authResponseFor(session, "device-b"));
      }
      if (path === "/auth/me") return Promise.resolve(session);
      throw new Error(`Unexpected API route in ordering test: ${path}`);
    });

    const failedLogin = login("a@example.invalid", "wrong-password");
    const succeedingLogin = login("b@example.invalid", "password-b");
    await firstPostStarted.promise;
    firstPost.reject(firstError);

    await expect(failedLogin).rejects.toBe(firstError);
    await expect(succeedingLogin).resolves.toEqual(
      authResponseFor(session, "device-b"),
    );

    expect(apiPaths()).toEqual(["/auth/login", "/auth/login", "/auth/me"]);
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: {
        workspace_id: "workspace-b",
        device_id: "published-workspace-b-device",
      },
    });
  });

  it("waits for a pending session POST before a public refresh reads", async () => {
    const session = sessionFor("workspace-current", "Workspace Current");
    const loginPost = deferred<AuthResponse>();
    const loginPostStarted = deferred<void>();
    apiMock.mockImplementation((path: string) => {
      if (path === "/auth/login") {
        loginPostStarted.resolve();
        return loginPost.promise;
      }
      if (path === "/auth/me") return Promise.resolve(session);
      throw new Error(`Unexpected API route in ordering test: ${path}`);
    });

    const pendingLogin = login("current@example.invalid", "password");
    await loginPostStarted.promise;
    const pendingRefresh = refreshAuth();

    expect(apiPaths()).toEqual(["/auth/login"]);

    loginPost.resolve(authResponseFor(session, "device-current"));
    await Promise.all([pendingLogin, pendingRefresh]);

    expect(apiPaths()).toEqual(["/auth/login", "/auth/me", "/auth/me"]);
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: { workspace_id: "workspace-current" },
    });
  });

  it("lets logout finish while an old password refresh remains unresolved", async () => {
    const oldSession = sessionFor("workspace-before-logout", "Before Logout");
    const passwordRead = deferred<Session>();
    const passwordReadStarted = deferred<void>();
    let authMeCalls = 0;
    apiMock.mockImplementation((path: string) => {
      if (path === "/auth/change-password") return Promise.resolve(undefined);
      if (path === "/auth/logout") return Promise.resolve(undefined);
      if (path === "/auth/me") {
        authMeCalls += 1;
        if (authMeCalls === 1) {
          passwordReadStarted.resolve();
          return passwordRead.promise;
        }
        return Promise.reject(unauthenticated());
      }
      if (path === "/auth/status") {
        return Promise.resolve(bootstrappedStatus());
      }
      throw new Error(`Unexpected API route in ordering test: ${path}`);
    });

    const passwordChange = changePassword("old-password", "new-password");
    await passwordReadStarted.promise;
    await logout();

    expect(get(authState)).toMatchObject({
      status: "anonymous",
      session: null,
    });

    passwordRead.resolve(oldSession);
    await passwordChange;

    expect(apiPaths()).toEqual([
      "/auth/change-password",
      "/auth/me",
      "/auth/logout",
      "/auth/me",
      "/auth/status",
    ]);
    expect(get(authState)).toMatchObject({
      status: "anonymous",
      session: null,
    });
  });

  it("does not let a stale bootstrap recovery failure replace a newer login", async () => {
    const session = sessionFor(
      "workspace-new",
      "Workspace New",
      "published-session-device",
    );
    const originalError = new ApiError("Setup expired", 410, null);
    const oldStatus = deferred<Record<string, unknown>>();
    const oldStatusStarted = deferred<void>();
    let authMeCalls = 0;
    apiMock.mockImplementation((path: string) => {
      if (path === "/auth/bootstrap") return Promise.reject(originalError);
      if (path === "/auth/login") {
        return Promise.resolve(authResponseFor(session, "device-new"));
      }
      if (path === "/auth/me") {
        authMeCalls += 1;
        if (authMeCalls === 1) return Promise.reject(unauthenticated());
        return Promise.resolve(session);
      }
      if (path === "/auth/status") {
        oldStatusStarted.resolve();
        return oldStatus.promise;
      }
      throw new Error(`Unexpected API route in ordering test: ${path}`);
    });

    const bootstrapRequest = bootstrap({
      email: "owner@example.invalid",
      password: "password",
      displayName: "Owner",
      workspaceName: "Workspace",
      bootstrapToken: "test-token",
    });
    await oldStatusStarted.promise;
    await login("new@example.invalid", "password");
    oldStatus.reject(new Error("old bootstrap status failed"));

    await expect(bootstrapRequest).rejects.toBe(originalError);
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: {
        workspace_id: "workspace-new",
        device_id: "published-session-device",
      },
    });
    expect(apiPaths()).toEqual([
      "/auth/bootstrap",
      "/auth/me",
      "/auth/status",
      "/auth/login",
      "/auth/me",
    ]);
  });
});
