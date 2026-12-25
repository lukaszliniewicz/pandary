// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import IdentitySettings from "./IdentitySettings.svelte";

const page = <T>(items: T[]) => ({
  items,
  total: items.length,
  next_cursor: null,
  has_more: false,
});

const { apiMock, notifyMock, authStore } = vi.hoisted(() => {
  const auth = {
    status: "authenticated",
    session: {
      role: "owner",
      workspace: { id: "workspace-1", name: "Home", slug: "home" },
    },
  };
  return {
    apiMock: vi.fn(),
    notifyMock: vi.fn(),
    authStore: {
      subscribe: (subscriber: (value: typeof auth) => void) => {
        subscriber(auth);
        return () => undefined;
      },
    },
  };
});

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({
  authState: authStore,
  refreshAuth: vi.fn(),
}));

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
  apiMock.mockImplementation(
    async (path: string, options?: { method?: string; json?: unknown }) => {
      if (path === "/identity/members" && !options) return [];
      if (path.startsWith("/identity/sessions?all_accounts=true"))
        return page([]);
      if (path.startsWith("/identity/devices?all_accounts=true"))
        return page([]);
      if (path === "/identity/audit?limit=200") return [];
      if (path === "/identity/members/attach" && options?.method === "POST") {
        return { id: "membership-2", email: "existing@example.test" };
      }
      throw new Error(`Unexpected API request: ${path}`);
    },
  );
});

afterEach(() => cleanup());

describe("identity workspace membership", () => {
  it("attaches an existing global account without asking for or changing its password", async () => {
    render(IdentitySettings);
    // Members, both registers, their active counts and the audit trail.
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(6));
    expect(apiMock).toHaveBeenCalledWith(
      "/identity/sessions?all_accounts=true&active_only=true&limit=1",
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Existing account" }),
    );
    expect(screen.queryByLabelText("Temporary password")).toBeNull();
    await fireEvent.input(screen.getByLabelText("Email"), {
      target: { value: "existing@example.test" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Add to workspace" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/identity/members/attach", {
        method: "POST",
        json: { email: "existing@example.test", role: "member" },
      }),
    );
    expect(notifyMock).toHaveBeenCalledWith(
      "Existing account added to this workspace.",
      "positive",
    );
  });

  it("hands the workspace over only to an administrator who can sign in", async () => {
    const person = (id: string, patch: object) => ({
      id,
      account_id: `account-${id}`,
      email: `${id}@example.test`,
      display_name: null,
      role: "admin",
      version: 3,
      active: true,
      must_change_password: false,
      created_at: "2026-12-01T10:00:00Z",
      updated_at: "2026-12-01T10:00:00Z",
      ...patch,
    });
    const read = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: object) => {
      if (path === "/identity/members" && !options)
        return Promise.resolve([
          person("ready", {}),
          person("member", { role: "member" }),
          person("fresh", { must_change_password: true }),
          person("gone", { active: false }),
        ]);
      if (path === "/identity/workspace/transfer-ownership")
        return Promise.resolve({});
      return read(path, options) as Promise<unknown>;
    });
    render(IdentitySettings);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Make owner" }),
    );
    expect(
      screen.getByRole("dialog", {
        name: "Make ready@example.test the owner?",
      }),
    ).toBeTruthy();
    await fireEvent.input(screen.getByLabelText("Your password"), {
      target: { value: "correct horse" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Hand over" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/identity/workspace/transfer-ownership",
        {
          method: "POST",
          json: {
            membership_id: "ready",
            expected_membership_version: 3,
            current_password: "correct horse",
          },
        },
      ),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(notifyMock).toHaveBeenCalledWith(
      "ready@example.test is the owner now.",
      "positive",
    );
  });
});
