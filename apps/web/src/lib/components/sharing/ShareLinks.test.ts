// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ShareLink } from "$lib/api/types";
import { answerConfirmation, confirmation } from "$lib/confirm.svelte";
import ShareLinks from "./ShareLinks.svelte";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", async (original) => ({
  ...(await original<typeof import("$lib/api/client")>()),
  api: apiMock,
}));

const link: ShareLink = {
  id: "link-1",
  node_id: "drill",
  title: "Cordless drill",
  created_by: "Test owner",
  created_at: "2026-12-24T09:00:00Z",
  expires_at: "2999-12-31T12:00:00Z",
  description: true,
  book: false,
  photo_count: 1,
  property_count: 2,
  opened_count: 0,
  last_opened_at: null,
};
let items: ShareLink[];

beforeEach(() => {
  items = [link];
  apiMock.mockReset();
  apiMock.mockImplementation(async (_path: string, request?: RequestInit) => {
    if (request?.method === "DELETE") items = [];
    return { items };
  });
});
afterEach(() => cleanup());

describe("links that work now", () => {
  it("stops one after asking", async () => {
    render(ShareLinks, { recordId: "drill", canStop: true });
    await screen.findByText(/Shared by link until 31 December 2999/);
    await fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    answerConfirmation(false);
    await waitFor(() => expect(confirmation.current).toBeNull());
    expect(items).toHaveLength(1);
    await fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    answerConfirmation(true);
    await waitFor(() =>
      expect(screen.queryByText(/Shared by link/)).toBeNull(),
    );
    expect(apiMock).toHaveBeenCalledWith("/share-links/link-1", {
      method: "DELETE",
    });
  });

  it("shows members that a record is shared, without the button", async () => {
    render(ShareLinks, { recordId: "drill", canStop: false });
    await screen.findByText(/Shared by link/);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("does not pass a failed read off as not shared", async () => {
    apiMock.mockRejectedValue(new Error("Offline"));
    render(ShareLinks, { recordId: "drill", canStop: true });
    expect((await screen.findByRole("alert")).textContent).toContain(
      "whether this record is shared",
    );
  });

  it("lists every link of the workspace", async () => {
    render(ShareLinks, { canStop: true });
    const record = await screen.findByRole("link", { name: "Cordless drill" });
    expect(record.getAttribute("href")).toContain("/catalogue/drill");
    screen.getByText(/Made by Test owner. Not opened yet/);
  });
});
