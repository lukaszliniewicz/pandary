import { get } from "svelte/store";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiMock, browserDeviceMock } = vi.hoisted(() => {
  const browserDevice = vi.fn(() => ({
    id: "test-browser",
    display_name: "Test browser",
    platform: "web" as const,
    app_version: "test",
    api_version: "v1",
  }));

  return {
    apiMock: vi.fn(),
    browserDeviceMock: browserDevice,
  };
});

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {
    constructor(
      message: string,
      readonly status: number,
    ) {
      super(message);
    }
  },
}));

vi.mock("$lib/browserDevice", () => ({
  browserDevice: browserDeviceMock,
}));

import { ApiError } from "$lib/api/client";
import {
  authState,
  bootstrap,
  login,
  logout,
  refreshAuth,
  switchWorkspace,
} from "./auth";

const installationId = "019fc000-0000-7000-8000-000000000001";
const canonicalOrigin = "https://pandary.example.test";
const expiresAt = "2026-08-11T08:00:00Z";

function status(
  bootstrapState:
    | "bootstrapped"
    | "available"
    | "expired"
    | "consumed"
    | "revoked"
    | "unavailable",
  overrides: Record<string, unknown> = {},
): Record<string, unknown> {
  const bootstrapped = bootstrapState === "bootstrapped";
  const available = bootstrapState === "available";
  return {
    bootstrapped,
    bootstrap_token_required: !bootstrapped && bootstrapState !== "unavailable",
    bootstrap_available: available,
    bootstrap_state: bootstrapState,
    expires_at:
      bootstrapped || bootstrapState === "unavailable" ? null : expiresAt,
    installation_id: installationId,
    canonical_origin: canonicalOrigin,
    ...overrides,
  };
}

const session = {
  account: {
    id: "account-1",
    email: "owner@example.test",
    display_name: "Owner",
    must_change_password: false,
  },
  workspace: {
    id: "workspace-1",
    name: "My things",
    slug: "my-things",
  },
};

function unauthenticated(): ApiError {
  return new ApiError("Not authenticated", 401, null);
}

beforeEach(() => {
  browserDeviceMock.mockClear();
  apiMock.mockReset();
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

describe("first-owner bootstrap", () => {
  it("sends the one-time setup code only in the protected bootstrap header", async () => {
    apiMock.mockResolvedValueOnce({}).mockResolvedValueOnce(session);

    await bootstrap({
      email: "owner@example.test",
      password: "correct horse battery staple",
      displayName: "Owner",
      workspaceName: "My things",
      bootstrapToken: "one-time-setup-code",
    });

    expect(apiMock).toHaveBeenNthCalledWith(1, "/auth/bootstrap", {
      method: "POST",
      headers: {
        "X-Pandary-Bootstrap-Token": "one-time-setup-code",
      },
      json: expect.objectContaining({
        email: "owner@example.test",
        workspace_name: "My things",
      }),
    });
    expect(JSON.stringify(apiMock.mock.calls[0]?.[1]?.json)).not.toContain(
      "one-time-setup-code",
    );
    expect(apiMock).toHaveBeenNthCalledWith(2, "/auth/me");
    expect(apiMock).toHaveBeenCalledTimes(2);
  });

  it("does not send a setup-code header when the server selected local setup", async () => {
    apiMock.mockResolvedValueOnce({}).mockResolvedValueOnce(session);

    await bootstrap({
      email: "owner@example.test",
      password: "correct horse battery staple",
      displayName: "Owner",
      workspaceName: "My things",
      bootstrapToken: "",
    });

    expect(apiMock.mock.calls[0]?.[1]).toMatchObject({
      method: "POST",
      headers: undefined,
    });
  });

  it("refreshes capability state after a bootstrap race while preserving the error", async () => {
    const race = new ApiError("Pandary is already set up", 409, null);
    apiMock
      .mockRejectedValueOnce(race)
      .mockRejectedValueOnce(unauthenticated())
      .mockResolvedValueOnce(status("bootstrapped"));

    await expect(
      bootstrap({
        email: "owner@example.test",
        password: "correct horse battery staple",
        displayName: "Owner",
        workspaceName: "My things",
        bootstrapToken: "one-time-setup-code",
      }),
    ).rejects.toBe(race);

    expect(get(authState)).toMatchObject({
      status: "anonymous",
      bootstrapped: true,
      bootstrapState: "bootstrapped",
      bootstrapAvailable: false,
      canonicalOrigin,
      installationId,
    });
    expect(apiMock).toHaveBeenNthCalledWith(2, "/auth/me");
    expect(apiMock).toHaveBeenNthCalledWith(3, "/auth/status");
  });

  it("leaves a wrong-code rejection on the available setup form", async () => {
    apiMock.mockRejectedValueOnce(
      new ApiError("Invalid setup code", 403, null),
    );

    await expect(
      bootstrap({
        email: "owner@example.test",
        password: "correct horse battery staple",
        displayName: "Owner",
        workspaceName: "My things",
        bootstrapToken: "wrong-code",
      }),
    ).rejects.toMatchObject({ status: 403 });

    expect(apiMock).toHaveBeenCalledTimes(1);
  });

  it("keeps a terminal setup response on the recovery screen when status refresh fails", async () => {
    const expired = new ApiError(
      "Bootstrap capability is no longer available",
      410,
      null,
    );
    apiMock
      .mockRejectedValueOnce(expired)
      .mockRejectedValueOnce(unauthenticated())
      .mockRejectedValueOnce(new Error("status offline"));

    await expect(
      bootstrap({
        email: "owner@example.test",
        password: "correct horse battery staple",
        displayName: "Owner",
        workspaceName: "My things",
        bootstrapToken: "expired-code",
      }),
    ).rejects.toBe(expired);

    expect(get(authState)).toEqual({
      status: "anonymous",
      bootstrapped: false,
      bootstrapTokenRequired: false,
      bootstrapAvailable: false,
      bootstrapState: "unavailable",
      bootstrapExpiresAt: null,
      installationId: null,
      canonicalOrigin: null,
      session: null,
    });
  });
});

describe("capability status state", () => {
  it.each([
    ["available", true, true],
    ["expired", false, true],
    ["revoked", false, true],
    ["consumed", false, true],
    ["unavailable", false, false],
    ["bootstrapped", false, false],
  ] as const)(
    "maps the complete %s status without retaining stale capability details",
    async (bootstrapState, bootstrapAvailable, bootstrapTokenRequired) => {
      apiMock
        .mockRejectedValueOnce(unauthenticated())
        .mockResolvedValueOnce(status(bootstrapState));

      await refreshAuth();

      expect(get(authState)).toEqual({
        status: "anonymous",
        bootstrapped: bootstrapState === "bootstrapped",
        bootstrapTokenRequired,
        bootstrapAvailable,
        bootstrapState,
        bootstrapExpiresAt:
          bootstrapState === "bootstrapped" || bootstrapState === "unavailable"
            ? null
            : expiresAt,
        installationId,
        canonicalOrigin,
        session: null,
      });
    },
  );

  it("keeps the authenticated fast path coherent without depending on status", async () => {
    apiMock.mockResolvedValueOnce(session);

    await refreshAuth();

    expect(get(authState)).toMatchObject({
      status: "authenticated",
      bootstrapped: true,
      bootstrapTokenRequired: false,
      bootstrapAvailable: false,
      bootstrapState: "bootstrapped",
      bootstrapExpiresAt: null,
      installationId: null,
      canonicalOrigin: null,
      session,
    });
    expect(apiMock).toHaveBeenCalledTimes(1);
  });

  it("fails closed when a partial upgrade returns an unknown capability state", async () => {
    apiMock.mockRejectedValueOnce(unauthenticated()).mockResolvedValueOnce(
      status("available", {
        bootstrap_state: "not-yet-understood",
        bootstrap_available: true,
      }),
    );

    await refreshAuth();

    expect(get(authState)).toMatchObject({
      status: "anonymous",
      bootstrapped: false,
      bootstrapState: "unavailable",
      bootstrapAvailable: false,
      canonicalOrigin: null,
      installationId: null,
    });
  });

  it.each([
    ["missing bootstrapped", { bootstrapped: undefined }],
    ["non-boolean bootstrapped", { bootstrapped: "false" }],
    ["missing token requirement", { bootstrap_token_required: undefined }],
    ["non-boolean token requirement", { bootstrap_token_required: "false" }],
    ["missing availability", { bootstrap_available: undefined }],
    ["non-boolean availability", { bootstrap_available: "true" }],
    ["inconsistent availability", { bootstrap_available: false }],
    ["missing expiry", { expires_at: null }],
    ["missing installation binding", { installation_id: null }],
    ["missing origin binding", { canonical_origin: null }],
  ] as const)(
    "fails closed for an available response with %s",
    async (_scenario, overrides) => {
      apiMock
        .mockRejectedValueOnce(unauthenticated())
        .mockResolvedValueOnce(status("available", overrides));

      await refreshAuth();

      expect(get(authState)).toEqual({
        status: "anonymous",
        bootstrapped: false,
        bootstrapTokenRequired: false,
        bootstrapAvailable: false,
        bootstrapState: "unavailable",
        bootstrapExpiresAt: null,
        installationId: null,
        canonicalOrigin: null,
        session: null,
      });
    },
  );

  it("clears stale capability details to a coherent fallback after logout if status cannot refresh", async () => {
    apiMock
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(unauthenticated())
      .mockRejectedValueOnce(new Error("status offline"));

    await logout();

    expect(get(authState)).toEqual({
      status: "anonymous",
      bootstrapped: true,
      bootstrapTokenRequired: false,
      bootstrapAvailable: false,
      bootstrapState: "bootstrapped",
      bootstrapExpiresAt: null,
      installationId: null,
      canonicalOrigin: null,
      session: null,
    });
  });
});

describe("multi-workspace login", () => {
  it("sends an optional workspace slug without storing credentials", async () => {
    apiMock.mockResolvedValueOnce({}).mockResolvedValueOnce(session);

    await login("member@example.test", "garage-password", " garage ");

    expect(apiMock).toHaveBeenNthCalledWith(1, "/auth/login", {
      method: "POST",
      json: expect.objectContaining({
        email: "member@example.test",
        password: "garage-password",
        workspace_slug: "garage",
        client_kind: "web",
      }),
    });
    expect(apiMock).toHaveBeenNthCalledWith(2, "/auth/me");
    expect(apiMock).toHaveBeenCalledTimes(2);
  });

  it("uses the account's first workspace when no slug is supplied", async () => {
    apiMock.mockResolvedValueOnce({}).mockResolvedValueOnce(session);

    await login("member@example.test", "garage-password");

    expect(apiMock.mock.calls[0]?.[1]?.json).toMatchObject({
      workspace_slug: null,
    });
  });

  it("keeps the browser installation hint across alternating-account logins", async () => {
    const accountASession = {
      ...session,
      device_id: "published-account-a-device",
    };
    const accountBSession = {
      ...session,
      device_id: "published-account-b-device",
      account: {
        ...session.account,
        id: "account-2",
        email: "member@example.test",
      },
    };
    const postAccountBDeviceId = "019fc000-0000-7000-8000-000000000003";
    apiMock
      .mockResolvedValueOnce({ device_id: "post-account-a-device" })
      .mockResolvedValueOnce(accountASession)
      .mockResolvedValueOnce({ device_id: postAccountBDeviceId })
      .mockResolvedValueOnce(accountBSession)
      .mockResolvedValueOnce({ device_id: "post-account-a-again-device" })
      .mockResolvedValueOnce(accountASession);

    await login("owner@example.test", "owner-password");
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: { device_id: "published-account-a-device" },
    });
    await login("member@example.test", "garage-password");
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: {
        account: { id: "account-2" },
        device_id: "published-account-b-device",
      },
    });
    await login("owner@example.test", "owner-password");

    for (const callIndex of [0, 2, 4]) {
      expect(apiMock.mock.calls[callIndex]?.[1]?.json).toMatchObject({
        device: { id: "test-browser" },
      });
    }
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: {
        account: { id: "account-1" },
        device_id: "published-account-a-device",
      },
    });
  });

  it("sends the same browser installation hint on repeated login", async () => {
    apiMock
      .mockResolvedValueOnce({ device_id: "post-device-one" })
      .mockResolvedValueOnce(session)
      .mockResolvedValueOnce({ device_id: "post-device-two" })
      .mockResolvedValueOnce(session);

    await login("member@example.test", "garage-password");
    await login("member@example.test", "garage-password");

    expect(apiMock.mock.calls[0]?.[1]?.json).toMatchObject({
      device: { id: "test-browser" },
    });
    expect(apiMock.mock.calls[2]?.[1]?.json).toMatchObject({
      device: { id: "test-browser" },
    });
  });

  it("rotates the browser session and refreshes authoritative workspace state", async () => {
    apiMock
      .mockResolvedValueOnce({
        device_id: "switch-response-device",
        workspace: { id: "workspace-2" },
      })
      .mockResolvedValueOnce({
        ...session,
        device_id: "published-workspace-device",
        workspace_id: "workspace-2",
        workspace: {
          id: "workspace-2",
          name: "Workshop",
          slug: "workshop",
        },
      });

    await switchWorkspace("workspace-2");

    expect(apiMock).toHaveBeenNthCalledWith(1, "/auth/switch-workspace", {
      method: "POST",
      json: { workspace_id: "workspace-2" },
    });
    expect(apiMock).toHaveBeenNthCalledWith(2, "/auth/me");
    expect(get(authState)).toMatchObject({
      status: "authenticated",
      session: {
        workspace_id: "workspace-2",
        device_id: "published-workspace-device",
      },
    });
  });
});
