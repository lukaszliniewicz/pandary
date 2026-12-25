// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import WorkspaceSwitcher from "./WorkspaceSwitcher.svelte";

const { apiMock, notifyMock, switchWorkspaceMock, authStore } = vi.hoisted(
  () => {
    const value = {
      status: "authenticated",
      session: {
        workspace_id: "workspace-1",
        workspace: { id: "workspace-1", name: "Home", slug: "home" },
      },
    };
    return {
      apiMock: vi.fn(),
      notifyMock: vi.fn(),
      switchWorkspaceMock: vi.fn(),
      authStore: {
        subscribe: (subscriber: (state: typeof value) => void) => {
          subscriber(value);
          return () => undefined;
        },
      },
    };
  },
);

vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({
  authState: authStore,
  switchWorkspace: switchWorkspaceMock,
}));

const workspaces = [
  {
    id: "workspace-1",
    name: "Home",
    slug: "home",
    role: "owner",
    membership_id: "membership-1",
    membership_version: 1,
    current: true,
  },
  {
    id: "workspace-2",
    name: "Workshop",
    slug: "workshop",
    role: "member",
    membership_id: "membership-2",
    membership_version: 2,
    current: false,
  },
];

beforeEach(() => {
  apiMock.mockReset().mockResolvedValue(workspaces);
  notifyMock.mockReset();
  switchWorkspaceMock.mockReset().mockResolvedValue({});
});

afterEach(() => cleanup());

describe("workspace switcher", () => {
  it("lists accessible workspaces and rotates into the selected one", async () => {
    render(WorkspaceSwitcher);
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/identity/workspaces"),
    );

    await fireEvent.click(screen.getByLabelText(/^Choose workspace/));
    expect(await screen.findByText("Workshop")).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: /Workshop/ }));

    await waitFor(() =>
      expect(switchWorkspaceMock).toHaveBeenCalledWith("workspace-2"),
    );
    expect(notifyMock).toHaveBeenCalledWith("Opened Workshop.", "positive");
  });
});
