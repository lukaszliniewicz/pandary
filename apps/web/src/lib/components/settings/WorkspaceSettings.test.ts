// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import WorkspaceSettings from "./WorkspaceSettings.svelte";

const { apiMock, notifyMock, switchWorkspaceMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  notifyMock: vi.fn(),
  switchWorkspaceMock: vi.fn(),
}));

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({ switchWorkspace: switchWorkspaceMock }));

const home = {
  id: "workspace-1",
  name: "Home",
  slug: "home",
  role: "owner",
  membership_id: "membership-1",
  membership_version: 1,
  current: true,
};
const workshop = {
  ...home,
  id: "workspace-2",
  name: "Workshop",
  slug: "workshop",
  membership_id: "membership-2",
  current: false,
};

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
  switchWorkspaceMock.mockReset().mockResolvedValue({});
  apiMock.mockImplementation(
    async (path: string, options?: { method?: string; json?: unknown }) => {
      if (path === "/identity/workspaces" && !options) return [home, workshop];
      if (path === "/identity/workspaces" && options?.method === "POST") {
        return {
          ...workshop,
          id: "workspace-3",
          name: "Studio",
          slug: "studio",
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    },
  );
});

afterEach(() => cleanup());

describe("workspace administration", () => {
  it("creates a separately seeded workspace with an optional canonical slug", async () => {
    render(WorkspaceSettings);
    expect(await screen.findByText("Workshop")).toBeTruthy();
    await fireEvent.input(screen.getByLabelText("Name"), {
      target: { value: "Studio" },
    });
    await fireEvent.input(screen.getByLabelText(/Address name/), {
      target: { value: "studio" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Create workspace" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/identity/workspaces", {
        method: "POST",
        json: { name: "Studio", slug: "studio" },
      }),
    );
  });

  it("opens another accessible workspace through session rotation", async () => {
    render(WorkspaceSettings);
    await fireEvent.click(await screen.findByRole("button", { name: "Open" }));
    await waitFor(() =>
      expect(switchWorkspaceMock).toHaveBeenCalledWith("workspace-2"),
    );
  });
});
