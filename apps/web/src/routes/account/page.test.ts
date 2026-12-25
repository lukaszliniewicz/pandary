// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { writable } from "svelte/store";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AccountPage from "./+page.svelte";

const page = <T>(items: T[]) => ({
  items,
  total: items.length,
  next_cursor: null,
  has_more: false,
});

const { apiMock, gotoMock, pageStore } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  gotoMock: vi.fn(),
  pageStore: { current: null as null | ReturnType<typeof writable<URL>> },
}));

vi.mock("$app/navigation", () => ({ goto: gotoMock }));
vi.mock("$app/paths", () => ({ resolve: (path: string) => path }));
vi.mock("$app/state", async () => {
  const { fromStore, writable } = await import("svelte/store");
  pageStore.current = writable(new URL("https://pandary.test/account"));
  const tracked = fromStore(pageStore.current);
  return {
    page: {
      get url() {
        return tracked.current;
      },
    },
  };
});
vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
}));
vi.mock("$lib/helpPairingQr", () => ({
  fetchPublicPairingUri: vi.fn(async () => null),
}));
vi.mock("$lib/stores/toasts", () => ({ notify: vi.fn() }));
vi.mock("$lib/stores/auth", async () => {
  const { readable } = await import("svelte/store");
  return {
    authState: readable({
      status: "authenticated",
      session: {
        account: { display_name: "Field Owner", email: "owner@example.test" },
        role: "owner",
        workspace: { name: "Field Lab", slug: "field-lab" },
      },
    }),
    changePassword: vi.fn(),
    logout: vi.fn(),
    refreshAuth: vi.fn(),
  };
});

function openAt(search: string): void {
  pageStore.current!.set(new URL(`https://pandary.test/account${search}`));
}

function requested(path: string): boolean {
  return apiMock.mock.calls.some(([called]) => called === path);
}

beforeEach(() => {
  apiMock.mockReset();
  gotoMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/auth/status")
      return { canonical_origin: null, installation_id: null };
    if (path === "/identity/sessions" || path === "/identity/devices")
      return page([]);
    if (path === "/integrations") return [];
    throw new Error(`Unexpected API request: ${path}`);
  });
  openAt("");
});

afterEach(cleanup);

describe("account page tabs", () => {
  it("opens on the account tab without loading sessions, devices or passwords", async () => {
    render(AccountPage);
    await waitFor(() => expect(requested("/auth/status")).toBe(true));

    expect(
      screen
        .getByRole("button", { name: "Account" })
        .getAttribute("aria-current"),
    ).toBe("page");
    expect(
      screen.getByRole("heading", { name: "Change password" }),
    ).toBeTruthy();
    expect(requested("/identity/sessions")).toBe(false);
    expect(requested("/identity/devices")).toBe(false);
    expect(requested("/integrations")).toBe(false);
  });

  it("names the chosen tab in the address without adding history", async () => {
    render(AccountPage);
    await fireEvent.click(
      screen.getByRole("button", { name: "MCP & integrations" }),
    );
    expect(gotoMock).toHaveBeenCalledWith("/account?tab=integrations", {
      replaceState: true,
      noScroll: true,
      keepFocus: true,
    });
  });

  it("loads sessions and devices only when their tab is open", async () => {
    openAt("?tab=sessions");
    render(AccountPage);

    expect(
      await screen.findByRole("heading", { name: "Registered devices" }),
    ).toBeTruthy();
    expect(requested("/identity/sessions")).toBe(true);
    expect(
      screen.queryByRole("heading", { name: "Change password" }),
    ).toBeNull();
    expect(requested("/auth/status")).toBe(false);
  });

  it("follows the address when it changes and ignores unknown tabs", async () => {
    openAt("?tab=elsewhere");
    render(AccountPage);
    expect(
      screen.getByRole("heading", { name: "Change password" }),
    ).toBeTruthy();

    openAt("?tab=integrations");
    expect(
      await screen.findByRole("heading", { name: "MCP & integrations" }),
    ).toBeTruthy();
    await waitFor(() => expect(requested("/integrations")).toBe(true));
    expect(
      screen
        .getByRole("button", { name: "MCP & integrations" })
        .getAttribute("aria-current"),
    ).toBe("page");
  });
});
