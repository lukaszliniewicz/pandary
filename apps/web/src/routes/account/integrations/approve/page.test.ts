// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ApprovalPage from "./+page.svelte";
import type { IntegrationApprovalRequest } from "$lib/integrations";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/stores/auth", async () => {
  const { readable } = await import("svelte/store");
  return {
    authState: readable({
      status: "authenticated",
      session: {
        account_id: "account",
        workspace_id: "workspace",
        session_id: "browser",
        account: { email: "owner@example.test" },
        workspace: { name: "Home", slug: "home" },
      },
    }),
  };
});
const request: IntegrationApprovalRequest = {
  user_code: "BCDF-GHJK-LMNP",
  name: "Codex on Fedora",
  scopes: ["catalogue:read", "processing:run", "review:write"],
  expires_in_days: 365,
  workspace_slug: "home",
  expires_at: "2099-01-01T00:00:00Z",
  status: "pending",
};
beforeEach(() => {
  apiMock.mockReset();
  window.history.replaceState(
    {},
    "",
    "/account/integrations/approve?code=BCDF-GHJK-LMNP",
  );
  apiMock.mockResolvedValue(request);
});
afterEach(cleanup);

describe("browser approval", () => {
  it("shows code, identity and permissions before sending an explicit approval", async () => {
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) =>
        options?.method === "POST"
          ? { status: "approved", credential: null }
          : request,
    );
    render(ApprovalPage);
    const approve = await screen.findByRole("button", {
      name: "Approve access",
    });
    expect(screen.getByText("owner@example.test")).toBeTruthy();
    expect(screen.getByText("BCDF-GHJK-LMNP")).toBeTruthy();
    expect(screen.getByText("Review proposals")).toBeTruthy();
    expect(
      apiMock.mock.calls.every(([, options]) => options?.method !== "POST"),
    ).toBe(true);
    await fireEvent.click(approve);
    await screen.findByText("Codex on Fedora is connected");
    expect(apiMock).toHaveBeenCalledWith(
      "/integration-authorizations/BCDF-GHJK-LMNP/decide",
      {
        method: "POST",
        headers: { "X-Pandary-Workspace-Id": "workspace" },
        json: { approve: true },
      },
    );
  });

  it("requires the requested workspace but still permits declining", async () => {
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) =>
        options?.method === "POST"
          ? { status: "denied", credential: null }
          : { ...request, workspace_slug: "other-home" },
    );
    render(ApprovalPage);
    const approve = await screen.findByRole("button", {
      name: "Approve access",
    });
    expect(approve.hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("alert").textContent).toContain("other-home");
    await fireEvent.click(screen.getByRole("button", { name: "Decline" }));
    await screen.findByText("Request declined. No app password was activated.");
    expect(
      apiMock.mock.calls.find(([, options]) => options?.method === "POST")?.[1]
        .json,
    ).toEqual({ approve: false });
  });

  it("does not approve expired requests", async () => {
    apiMock.mockResolvedValue({
      ...request,
      expires_at: "2000-01-01T00:00:00Z",
    });
    render(ApprovalPage);
    await screen.findByText(
      "This request expired. Start a new login in your terminal.",
    );
    expect(screen.queryByRole("button", { name: "Approve access" })).toBeNull();
    expect(
      apiMock.mock.calls.every(([, options]) => options?.method !== "POST"),
    ).toBe(true);
  });

  it("retains an approved decision after its consent window expires", async () => {
    apiMock.mockResolvedValue({
      ...request,
      status: "approved",
      expires_at: "2000-01-01T00:00:00Z",
    });
    render(ApprovalPage);
    await screen.findByText(
      "This request has already been approved. Return to your terminal.",
    );
    expect(screen.queryByText(/This request expired/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Approve access" })).toBeNull();
  });

  it("keeps a failed decision visible and lets the user reload its actual state", async () => {
    let decided = false;
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) => {
        if (options?.method === "POST") {
          decided = true;
          throw new Error("Connection interrupted");
        }
        return { ...request, status: decided ? "approved" : "pending" };
      },
    );
    render(ApprovalPage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Approve access" }),
    );
    await screen.findByRole("alert");
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Reload request" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Reload request" }),
    );
    await screen.findByText(
      "This request has already been approved. Return to your terminal.",
    );
    expect(
      apiMock.mock.calls.filter(([, options]) => options?.method === "POST")
        .length,
    ).toBe(1);
  });
});
