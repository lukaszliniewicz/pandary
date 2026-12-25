// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AccountSecurity from "./AccountSecurity.svelte";

const page = <T>(items: T[]) => ({
  items,
  total: items.length,
  next_cursor: null,
  has_more: false,
});

const {
  apiMock,
  fetchPairingMock,
  encodeMock,
  changePasswordMock,
  logoutMock,
  refreshAuthMock,
} = vi.hoisted(() => ({
  apiMock: vi.fn(),
  changePasswordMock: vi.fn(),
  logoutMock: vi.fn(),
  refreshAuthMock: vi.fn(),
  fetchPairingMock: vi.fn(),
  encodeMock: vi.fn((value: string) => ({ size: 1, data: [[value]] })),
}));

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
}));
vi.mock("$lib/helpPairingQr", () => ({
  fetchPublicPairingUri: fetchPairingMock,
}));
vi.mock("uqr", () => ({ encode: encodeMock }));
vi.mock("$lib/secondFactor", async (importOriginal) => ({
  ...(await importOriginal<typeof import("$lib/secondFactor")>()),
  secondFactorStatus: () =>
    Promise.resolve({
      enabled: false,
      confirmed_at: null,
      recovery_codes_left: 0,
    }),
}));
vi.mock("$lib/stores/toasts", () => ({ notify: vi.fn() }));
vi.mock("$lib/stores/auth", async () => {
  const { readable } = await import("svelte/store");
  return {
    authState: readable({
      status: "authenticated",
      session: {
        account: {
          display_name: "Field Owner",
          email: "owner@example.test",
        },
        role: "owner",
        workspace: { name: "Field Lab", slug: "field-lab" },
      },
    }),
    changePassword: changePasswordMock,
    logout: logoutMock,
    refreshAuth: refreshAuthMock,
  };
});

const activePhone = {
  id: "session-phone",
  account_id: "account-1",
  account_email: "owner@example.test",
  device_id: "device-phone",
  device_name: "Pixel 8",
  client_kind: "mobile",
  created_at: "2026-08-22T00:00:00Z",
  last_used_at: "2026-08-22T01:00:00Z",
  expires_at: "2026-09-22T00:00:00Z",
  refresh_expires_at: "2026-09-22T00:00:00Z",
  revoked_at: null,
  active: true,
  current: false,
};

const revokedApiToken = {
  ...activePhone,
  id: "session-api",
  device_id: "device-api",
  device_name: "Field test API",
  revoked_at: "2026-08-22T02:00:00Z",
  active: false,
};

const activeBrowserSession = {
  ...activePhone,
  id: "session-browser",
  device_id: "device-browser",
  device_name: "Linux x86_64 browser",
  client_kind: "web",
  refresh_expires_at: null,
};

const activeDevice = {
  id: "device-phone",
  account_id: "account-1",
  account_email: "owner@example.test",
  display_name: "Pixel 8",
  platform: "android",
  app_version: "0.2.0",
  api_version: "1",
  last_seen_at: "2026-08-22T01:00:00Z",
  revoked_at: null,
  created_at: "2026-08-22T00:00:00Z",
  current: false,
};

const revokedApiDevice = {
  ...activeDevice,
  id: "device-api",
  display_name: "Field test API",
  platform: "other",
  revoked_at: "2026-08-22T02:00:00Z",
};

const activeBrowserDevice = {
  ...activeDevice,
  id: "device-browser",
  display_name: "Linux x86_64 browser",
  platform: "web",
};

const publicInstallationId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613";
const publicOrigin = "https://pandary.example.test";
const privatePairingUri =
  `pandary://pair/?v=1&origin=${encodeURIComponent("https://pandary.local")}` +
  `&id=${publicInstallationId}&ca_der=${"A".repeat(64)}` +
  `&ca_sha256=${"B".repeat(43)}`;
let statusResponse: {
  canonical_origin: string | null;
  installation_id: string | null;
} = { canonical_origin: null, installation_id: null };
let grantOrigin = publicOrigin;
let grantInstallationId = publicInstallationId;
let grantLifetimeMs = 90_000;

beforeEach(() => {
  apiMock.mockReset();
  changePasswordMock.mockReset();
  logoutMock.mockReset();
  refreshAuthMock.mockReset();
  fetchPairingMock.mockReset();
  fetchPairingMock.mockResolvedValue(null);
  encodeMock.mockClear();
  statusResponse = { canonical_origin: null, installation_id: null };
  grantOrigin = publicOrigin;
  grantInstallationId = publicInstallationId;
  grantLifetimeMs = 90_000;
  apiMock.mockImplementation(
    async (path: string, options?: { method?: string; json?: unknown }) => {
      if (path === "/identity/sessions") {
        return page([activePhone, activeBrowserSession, revokedApiToken]);
      }
      if (path === "/identity/devices") {
        return page([activeDevice, activeBrowserDevice, revokedApiDevice]);
      }
      if (path === "/auth/status") {
        return statusResponse;
      }
      if (path === "/auth/pairing-grants" && options?.method === "POST") {
        return {
          id: "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
          grant: "grant_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
          expires_at: new Date(Date.now() + grantLifetimeMs).toISOString(),
          installation_id: grantInstallationId,
          canonical_origin: grantOrigin,
          account: {
            id: "account-1",
            email: "owner@example.test",
            display_name: "Field Owner",
            must_change_password: false,
          },
          workspace: {
            id: "workspace-1",
            name: "Field Lab",
            slug: "field-lab",
          },
        };
      }
      if (
        path.includes("/auth/pairing-grants/") &&
        options?.method === "POST"
      ) {
        return undefined;
      }
      throw new Error(`Unexpected API request: ${path}`);
    },
  );
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("account security", () => {
  it("exposes a stable anchor for phone connection", () => {
    render(AccountSecurity);
    expect(document.getElementById("connect-phone")).toBeTruthy();
  });

  it("leaves sessions and devices to their own tab", async () => {
    render(AccountSecurity);
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/auth/status", expect.anything()),
    );
    const paths = apiMock.mock.calls.map(([path]) => path);
    expect(paths).not.toContain("/identity/sessions");
    expect(paths).not.toContain("/identity/devices");
  });

  it("issues a public platform-trust sign-in QR only after an explicit click", async () => {
    statusResponse = {
      canonical_origin: publicOrigin,
      installation_id: publicInstallationId,
    };
    render(AccountSecurity);
    const action = await screen.findByRole("button", {
      name: /sign in this phone/i,
    });
    await waitFor(() =>
      expect((action as HTMLButtonElement).disabled).toBe(false),
    );
    await fireEvent.click(action);
    await waitFor(() =>
      expect(
        screen.getByRole("img", { name: "One-use phone sign-in QR code" }),
      ).toBeTruthy(),
    );

    const uri = new URL((encodeMock.mock.calls.at(-1) as [string])[0]);
    expect(uri.protocol).toBe("pandary:");
    expect(uri.hostname).toBe("signin");
    expect([...uri.searchParams.keys()].sort()).toEqual(
      ["account", "grant", "id", "origin", "trust", "v", "workspace"].sort(),
    );
    expect(uri.searchParams.get("trust")).toBe("platform");
    expect(uri.searchParams.get("account")).toBe("Field Owner");
    expect(uri.searchParams.get("workspace")).toBe("Field Lab");
    expect(
      apiMock.mock.calls.some(
        ([path, options]) =>
          path === "/auth/pairing-grants" && options?.method === "POST",
      ),
    ).toBe(true);
  });

  it("preserves exact private-CA fields and never downgrades malformed private pairing", async () => {
    fetchPairingMock.mockResolvedValue(privatePairingUri);
    grantOrigin = "https://pandary.local";
    grantInstallationId = publicInstallationId;
    render(AccountSecurity);
    const action = await screen.findByRole("button", {
      name: /sign in this phone/i,
    });
    await waitFor(() =>
      expect((action as HTMLButtonElement).disabled).toBe(false),
    );
    await fireEvent.click(action);
    await waitFor(() =>
      expect(
        screen.getByRole("img", { name: "One-use phone sign-in QR code" }),
      ).toBeTruthy(),
    );

    const uri = new URL((encodeMock.mock.calls.at(-1) as [string])[0]);
    expect([...uri.searchParams.keys()].sort()).toEqual(
      [
        "account",
        "ca_der",
        "ca_sha256",
        "grant",
        "id",
        "origin",
        "trust",
        "v",
        "workspace",
      ].sort(),
    );
    expect(uri.searchParams.get("trust")).toBe("private_ca");
    expect(uri.searchParams.get("ca_der")).toBe("A".repeat(64));
    expect(uri.searchParams.get("ca_sha256")).toBe("B".repeat(43));

    cleanup();
    fetchPairingMock.mockResolvedValue(
      privatePairingUri.replace("&ca_sha256=" + "B".repeat(43), ""),
    );
    render(AccountSecurity);
    const firstAction = await screen.findByRole("button", {
      name: /sign in this phone/i,
    });
    await waitFor(() =>
      expect((firstAction as HTMLButtonElement).disabled).toBe(false),
    );
    await fireEvent.click(firstAction);
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent ?? "").toMatch(
        /private server pairing artifact is malformed/i,
      ),
    );
  });

  it("revokes before regeneration and removes the bearer QR after cancel", async () => {
    statusResponse = {
      canonical_origin: publicOrigin,
      installation_id: publicInstallationId,
    };
    render(AccountSecurity);
    const action = await screen.findByRole("button", {
      name: /sign in this phone/i,
    });
    await waitFor(() =>
      expect((action as HTMLButtonElement).disabled).toBe(false),
    );
    await fireEvent.click(action);
    await waitFor(() =>
      expect(
        screen.getByRole("img", { name: "One-use phone sign-in QR code" }),
      ).toBeTruthy(),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Regenerate phone sign-in QR" }),
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([path, options]) =>
            path === "/auth/pairing-grants" && options?.method === "POST",
        ).length,
      ).toBe(2),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("img", { name: "One-use phone sign-in QR code" }),
      ).toBeTruthy(),
    );
    expect(
      apiMock.mock.calls.some(
        ([path]) =>
          path ===
          "/auth/pairing-grants/018f159f-7ce2-7dc1-b15e-4c4f96a20613/revoke",
      ),
    ).toBe(true);

    await fireEvent.click(
      screen.getByRole("button", { name: "Cancel and revoke" }),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole("img", { name: "One-use phone sign-in QR code" }),
      ).toBeNull(),
    );
    expect(document.body.textContent).not.toContain(
      "grant_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
    );
  });

  it("shows an expired state without issuing another grant automatically", async () => {
    statusResponse = {
      canonical_origin: publicOrigin,
      installation_id: publicInstallationId,
    };
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    grantLifetimeMs = 250;
    render(AccountSecurity);
    const action = await screen.findByRole("button", {
      name: /sign in this phone/i,
    });
    await waitFor(() =>
      expect((action as HTMLButtonElement).disabled).toBe(false),
    );
    await fireEvent.click(action);
    await waitFor(() =>
      expect(
        screen.getByRole("img", { name: "One-use phone sign-in QR code" }),
      ).toBeTruthy(),
    );
    vi.advanceTimersByTime(1_100);
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toMatch(/expired/i),
    );
    expect(
      apiMock.mock.calls.filter(
        ([path, options]) =>
          path === "/auth/pairing-grants" && options?.method === "POST",
      ).length,
    ).toBe(1);
  });
  it("retains the sign-in QR when cancellation fails so revocation can be retried", async () => {
    statusResponse = {
      canonical_origin: publicOrigin,
      installation_id: publicInstallationId,
    };
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string; json?: unknown }) => {
        if (path.endsWith("/revoke")) throw new Error("Revocation unavailable");
        return original(path, options);
      },
    );
    render(AccountSecurity);
    const issue = await screen.findByRole("button", {
      name: /sign in this phone/i,
    });
    await waitFor(() => expect(issue).toHaveProperty("disabled", false));
    await fireEvent.click(issue);
    await screen.findByRole("img", { name: "One-use phone sign-in QR code" });
    await fireEvent.click(
      screen.getByRole("button", { name: "Cancel and revoke" }),
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(([path]) => path.endsWith("/revoke")),
      ).toBe(true),
    );
    expect(
      screen.getByRole("img", { name: "One-use phone sign-in QR code" }),
    ).toBeTruthy();
  });
  it("keeps native password binding, freezes the submitted draft and clears it after success", async () => {
    let complete!: () => void;
    changePasswordMock.mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          complete = resolve;
        }),
    );
    render(AccountSecurity);
    await screen.findByRole("heading", { name: "Change password" });
    await fireEvent.input(screen.getByLabelText("Current password"), {
      target: { value: " original password " },
    });
    for (const label of ["New password", "Repeat new password"])
      await fireEvent.input(screen.getByLabelText(label), {
        target: { value: " new password 123 " },
      });
    await fireEvent.click(
      screen.getByRole("button", { name: "Show New password" }),
    );
    expect(screen.getByLabelText("New password")).toHaveProperty(
      "type",
      "text",
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Change password" }),
    );
    expect(changePasswordMock).toHaveBeenCalledExactlyOnceWith(
      " original password ",
      " new password 123 ",
    );
    expect(screen.getByLabelText("New password")).toHaveProperty(
      "disabled",
      true,
    );
    expect(
      screen.getByRole("button", { name: "Sign out on this browser" }),
    ).toHaveProperty("disabled", true);
    complete();
    await waitFor(() =>
      expect(screen.getByLabelText("New password")).toHaveProperty("value", ""),
    );
  });

  it("rejects mismatched password confirmation without a write", async () => {
    render(AccountSecurity);
    await fireEvent.input(screen.getByLabelText("New password"), {
      target: { value: "different password" },
    });
    await fireEvent.submit(
      screen.getByRole("button", { name: "Change password" }).closest("form")!,
    );
    expect(screen.getByRole("alert").textContent).toContain("do not match");
    expect(changePasswordMock).not.toHaveBeenCalled();
  });

  it("revokes a late issued grant after teardown without encoding or displaying it", async () => {
    statusResponse = {
      canonical_origin: publicOrigin,
      installation_id: publicInstallationId,
    };
    let complete!: (value: unknown) => void;
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string; json?: unknown }) => {
        if (path === "/auth/pairing-grants")
          return new Promise((resolve) => {
            complete = resolve;
          });
        return original(path, options);
      },
    );
    const view = render(AccountSecurity);
    const action = await screen.findByRole("button", {
      name: /sign in this phone/i,
    });
    await waitFor(() => expect(action).toHaveProperty("disabled", false));
    await fireEvent.click(action);
    view.unmount();
    complete({
      id: publicInstallationId,
      grant: "grant_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
      expires_at: new Date(Date.now() + 90_000).toISOString(),
    });
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        `/auth/pairing-grants/${publicInstallationId}/revoke`,
        { method: "POST" },
      ),
    );
    expect(
      encodeMock.mock.calls.some(([uri]) =>
        uri.startsWith("pandary://signin/"),
      ),
    ).toBe(false);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("discards a known grant if the issuing server identity changed", async () => {
    statusResponse = {
      canonical_origin: publicOrigin,
      installation_id: publicInstallationId,
    };
    grantOrigin = "https://other.example.test";
    render(AccountSecurity);
    const action = await screen.findByRole("button", {
      name: /sign in this phone/i,
    });
    await waitFor(() => expect(action).toHaveProperty("disabled", false));
    await fireEvent.click(action);
    await screen.findByText(
      "The server origin changed while issuing the sign-in grant.",
    );
    expect(apiMock).toHaveBeenCalledWith(
      `/auth/pairing-grants/${publicInstallationId}/revoke`,
      { method: "POST" },
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps cancellation locked, traps keyboard focus and restores focus after confirmed revoke", async () => {
    statusResponse = {
      canonical_origin: publicOrigin,
      installation_id: publicInstallationId,
    };
    let complete!: () => void;
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string; json?: unknown }) => {
        if (path.endsWith("/revoke"))
          return new Promise<void>((resolve) => {
            complete = resolve;
          });
        return original(path, options);
      },
    );
    render(AccountSecurity);
    const issue = await screen.findByRole("button", {
      name: /sign in this phone/i,
    });
    await waitFor(() => expect(issue).toHaveProperty("disabled", false));
    issue.focus();
    await fireEvent.click(issue);
    const close = await screen.findByRole("button", {
      name: "Close phone sign-in QR",
    });
    await waitFor(() => expect(document.activeElement).toBe(close));
    await fireEvent.keyDown(close, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Cancel and revoke" }),
    );
    await fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(
      screen.getByRole("button", { name: "Regenerate phone sign-in QR" }),
    ).toHaveProperty("disabled", true);
    expect(
      screen.getByRole("img", { name: "One-use phone sign-in QR code" }),
    ).toBeTruthy();
    complete();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(issue));
  });
});
