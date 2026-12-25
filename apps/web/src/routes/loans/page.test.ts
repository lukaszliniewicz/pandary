// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LoansPage from "./+page.svelte";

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

const item = (overrides: Record<string, unknown>) => ({
  node_id: "drill",
  title: "Drill",
  kind: { key: "item", display_name: "Item" },
  place: "Shed",
  representative_media_id: null,
  lent_to: "Anna",
  lent_on: "2026-12-01",
  due_back: null,
  node_revision: 4,
  ...overrides,
});
let list: Record<string, unknown>;

beforeEach(() => {
  list = {
    items: [
      item({}),
      item({ node_id: "novel", title: "Novel", lent_to: "anna", place: null }),
      item({
        node_id: "tent",
        title: "Tent",
        lent_to: "Tom",
        lent_on: null,
        due_back: "2020-01-01",
      }),
    ],
    total: 3,
    borrowers: [],
  };
  notifyMock.mockReset();
  apiMock.mockReset();
  apiMock.mockImplementation(async (path: string) =>
    path === "/catalogue/commands" ? { nodes: [] } : list,
  );
});
afterEach(() => cleanup());

const sent = () =>
  apiMock.mock.calls.find(([path]) => path === "/catalogue/commands")![1].json
    .commands;

describe("Lent out", () => {
  it("shows who has what, since when and what is late", async () => {
    render(LoansPage);
    const anna = await screen.findByRole("region", { name: "Anna" });
    expect(within(anna).getAllByText("Since 1 December 2026")).toHaveLength(2);
    expect(within(anna).getByText("Belongs in Shed")).toBeTruthy();
    expect(within(anna).getByText("No place")).toBeTruthy();
    const tom = screen.getByRole("region", { name: "Tom" });
    expect(within(tom).getByText("Since when is not known")).toBeTruthy();
    expect(
      within(tom)
        .getByText(/Due back 1 January 2020/)
        .classList.contains("late"),
    ).toBe(true);
    expect(within(tom).queryByText(/are back/)).toBeNull();
  });

  it("takes one thing back, or everything a person has", async () => {
    render(LoansPage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Tent: returned" }),
    );
    expect(sent()).toEqual([
      { op: "return", node: "tent", expected_version: 4 },
    ]);
    apiMock.mockClear();
    await fireEvent.click(
      await screen.findByRole("button", { name: "All 2 are back" }),
    );
    expect(sent().map((command: { node: string }) => command.node)).toEqual([
      "drill",
      "novel",
    ]);
  });

  it("tells nothing lent from nothing loaded", async () => {
    list = { items: [], total: 0, borrowers: ["Anna"] };
    render(LoansPage);
    await screen.findByText("Everything is at home");
    cleanup();
    apiMock.mockRejectedValue(new Error("No connection"));
    render(LoansPage);
    await screen.findByText(/No connection/);
    expect(screen.queryByText("Everything is at home")).toBeNull();
  });
});
