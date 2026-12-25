// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import DuePage from "./+page.svelte";
import { addInterval, localToday } from "$lib/dueDates";

const { apiMock, notifyMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  notifyMock: vi.fn(),
}));
vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class extends Error {},
  mediaUrl: (id: string) => `/media/${id}`,
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

const today = localToday();
const item = (overrides: Record<string, unknown>) => ({
  node_id: "boiler",
  title: "Boiler",
  kind: { key: "item", display_name: "Item" },
  place: "Cellar",
  representative_media_id: null,
  reason: "service",
  due_on: "2020-01-01",
  lent_to: null,
  lent_on: null,
  node_revision: 3,
  ...overrides,
});
let list: Record<string, unknown>;

beforeEach(() => {
  list = {
    items: [
      item({}),
      item({
        node_id: "drill",
        title: null,
        place: null,
        reason: "warranty",
        due_on: addInterval(today, 1, "days"),
      }),
    ],
    total: 2,
    overdue: 1,
  };
  apiMock.mockReset();
  notifyMock.mockReset();
  apiMock.mockImplementation(async (path: string) =>
    path === "/catalogue/commands" ? { commands: [] } : list,
  );
});
afterEach(() => cleanup());

describe("Coming up", () => {
  it("separates what is overdue from what is ahead", async () => {
    render(DuePage);
    const overdue = await screen.findByRole("region", { name: "Overdue" });
    expect(within(overdue).getByText("Boiler")).toBeTruthy();
    expect(within(overdue).getByText("Service 1 January 2020")).toBeTruthy();
    const ahead = screen.getByRole("region", { name: "Coming up" });
    expect(within(ahead).getByText("Unnamed (Item)")).toBeTruthy();
    expect(within(ahead).getByText("Tomorrow")).toBeTruthy();
    expect(within(ahead).queryByRole("button")).toBeNull();
    expect(apiMock).toHaveBeenCalledWith(
      `/catalogue/due?today=${today}&within_days=60&limit=200`,
    );
  });

  it("records a service and reads the list again", async () => {
    render(DuePage);
    const button = await screen.findByRole("button", {
      name: "Boiler: serviced today",
    });
    list = { items: [], total: 0, overdue: 0 };
    await fireEvent.click(button);
    await screen.findByText("Nothing due in the next two months");
    const [, request] = apiMock.mock.calls.find(
      ([path]) => path === "/catalogue/commands",
    )!;
    expect(request.json.commands).toEqual([
      {
        op: "set_property",
        node: "boiler",
        key: "last_serviced",
        value: today,
      },
    ]);
    expect(notifyMock).toHaveBeenCalledWith(
      "Boiler was serviced today.",
      "positive",
    );
  });

  it("keeps the list and says so when a service cannot be saved", async () => {
    render(DuePage);
    const button = await screen.findByRole("button", {
      name: "Boiler: serviced today",
    });
    apiMock.mockRejectedValueOnce(new Error("Last serviced is retired."));
    await fireEvent.click(button);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Last serviced is retired.",
        "danger",
      ),
    );
    expect(screen.getByText("Boiler")).toBeTruthy();
  });

  it("says who has a thing that is due back, and takes it back", async () => {
    list = {
      items: [item({ reason: "loan", lent_to: "Anna", lent_on: "2019-12-01" })],
      total: 1,
      overdue: 1,
    };
    apiMock.mockImplementation(async (path: string) =>
      path === "/catalogue/commands" ? { nodes: [] } : list,
    );
    render(DuePage);
    await screen.findByText("Due back 1 January 2020");
    expect(screen.getByText("Lent to Anna · Cellar")).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Boiler: returned" }),
    );
    const [, request] = apiMock.mock.calls.find(
      ([path]) => path === "/catalogue/commands",
    )!;
    expect(request.json.commands).toEqual([
      { op: "return", node: "boiler", expected_version: 3 },
    ]);
  });

  it("looks a year ahead, and never calls a failed read empty", async () => {
    render(DuePage);
    await screen.findByText("Boiler");
    await fireEvent.click(
      screen.getByRole("button", { name: "Look a year ahead" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        `/catalogue/due?today=${today}&within_days=366&limit=200`,
      ),
    );
    cleanup();
    apiMock.mockRejectedValue(new Error("No connection"));
    render(DuePage);
    await screen.findByText(/No connection/);
    expect(screen.queryByText(/Nothing due/)).toBeNull();
  });
});
