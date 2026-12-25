// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SessionsAndDevices from "./SessionsAndDevices.svelte";

const page = <T>(items: T[]) => ({
  items,
  total: items.length,
  next_cursor: null,
  has_more: false,
});

const { apiMock, refreshAuthMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  refreshAuthMock: vi.fn(),
}));

vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: vi.fn() }));
vi.mock("$lib/stores/auth", () => ({ refreshAuth: refreshAuthMock }));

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

beforeEach(() => {
  apiMock.mockReset();
  refreshAuthMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/identity/sessions")
      return page([activePhone, activeBrowserSession, revokedApiToken]);
    if (path === "/identity/devices")
      return page([activeDevice, activeBrowserDevice, revokedApiDevice]);
    throw new Error(`Unexpected API request: ${path}`);
  });
});

afterEach(cleanup);

describe("sessions and devices", () => {
  it("keeps active records in the main view and labels Android as a phone", async () => {
    render(SessionsAndDevices);
    await waitFor(() =>
      expect(screen.getAllByText("Pixel 8").length).toBeGreaterThan(0),
    );

    expect(screen.getByText(/Phone \/ mobile app/)).toBeTruthy();
    expect(screen.getAllByText(/Browser ·/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Linux x86_64 browser").length).toBeGreaterThan(
      0,
    );
    const revokedDisclosure = screen
      .getByText("Show expired and revoked sessions (1)")
      .closest("details");
    expect(revokedDisclosure?.open).toBe(false);
  });

  it("keeps revoked history behind a disclosure and uses truthful token wording", async () => {
    render(SessionsAndDevices);
    const disclosure = await screen.findByText(
      "Show expired and revoked sessions (1)",
    );
    await fireEvent.click(disclosure);

    expect(disclosure.closest("details")?.open).toBe(true);
    expect(screen.getAllByText(/App or API token/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Revoked/).length).toBeGreaterThan(0);
  });

  it("puts expired sessions in the history disclosure with an expired label", async () => {
    const expiredBrowserSession = {
      ...activeBrowserSession,
      id: "session-expired",
      device_name: "Old browser",
      expires_at: "2026-08-01T00:00:00Z",
      active: false,
    };
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/identity/sessions")
        return page([activePhone, expiredBrowserSession]);
      if (path === "/identity/devices") return page([activeDevice]);
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(SessionsAndDevices);
    const disclosure = await screen.findByText(
      "Show expired and revoked sessions (1)",
    );
    await fireEvent.click(disclosure);
    expect(screen.getAllByText(/^Expired /).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Old browser").length).toBeGreaterThan(0);
  });

  it("refreshes authentication after current-session revocation, preserving the endpoint contract", async () => {
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path === "/identity/sessions")
        return page([{ ...activeBrowserSession, current: true }]);
      if (path.endsWith("/revoke")) return undefined;
      return original(path, options);
    });
    render(SessionsAndDevices);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Revoke this session" }),
    );
    await waitFor(() => expect(refreshAuthMock).toHaveBeenCalledOnce());
    expect(apiMock).toHaveBeenCalledWith(
      "/identity/sessions/session-browser/revoke",
      { method: "POST" },
    );
  });

  it("reports a failed read and recovers on refresh", async () => {
    const original = apiMock.getMockImplementation()!;
    let reads = 0;
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path === "/identity/sessions" && ++reads === 1)
        throw new Error("Sessions are unavailable");
      return original(path, options);
    });
    render(SessionsAndDevices);
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Sessions are unavailable",
    );

    await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByText("Show expired and revoked sessions (1)");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
