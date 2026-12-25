// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import HomePage from "./+page.svelte";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
const nothingDue = { items: [], total: 0, overdue: 0 };
vi.mock("$lib/api/client", () => ({
  api: apiMock,
  mediaUrl: (id: string, variant: string) => `/media/${id}?variant=${variant}`,
}));

let summary: Record<string, unknown>;
// The card leaves out the year for dates in the current one.
const thisYearFirstOfDecember = `${new Date().getFullYear()}-12-01T09:00:00Z`;

beforeEach(() => {
  summary = {
    active: 0,
    waiting_external: 0,
    oldest_waiting_external_at: null,
    failed: 0,
    waiting_external_profiles: [],
  };
  apiMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/catalogue?limit=8") return { results: [] };
    if (path === "/jobs/summary") return summary;
    if (path.startsWith("/catalogue/due?")) return nothingDue;
    if (path.startsWith("/catalogue/stock?")) return { total_to_buy: 0 };
    if (path === "/review?limit=1")
      return { proposals: [], affected_record_count: 0, pending_count: 0 };
    throw new Error(`Unexpected request: ${path}`);
  });
});
afterEach(() => cleanup());

describe("Home dashboard loading", () => {
  it("shows recent records as thumbnails, not original photos", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/catalogue?limit=8")
        return {
          results: [
            {
              id: "record-1",
              title: "Brass lamp",
              kind: { key: "item", display_name: "Item" },
              record_state: "ready",
              representative_media_id: "photo-1",
            },
          ],
        };
      if (path === "/jobs/summary") return summary;
      return { proposals: [], affected_record_count: 0, pending_count: 0 };
    });
    const { container } = render(HomePage);
    await screen.findByText("Brass lamp");
    expect(
      container.querySelector(".recent-media img")?.getAttribute("src"),
    ).toBe("/media/photo-1?variant=thumbnail");
  });

  it("mentions dates only when something is due", async () => {
    const recent = {
      results: [
        {
          id: "record-1",
          title: "Boiler",
          kind: { key: "item", display_name: "Item" },
          record_state: "ready",
          representative_media_id: null,
        },
      ],
    };
    const base = apiMock.getMockImplementation()!;
    let due = nothingDue;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/catalogue?limit=8") return recent;
      if (path.startsWith("/catalogue/due?")) return due;
      return base(path);
    });
    const first = render(HomePage);
    await screen.findByText("Boiler");
    expect(
      screen.queryByRole("link", { name: "See what is coming up" }),
    ).toBeNull();
    first.unmount();

    due = { items: [], total: 5, overdue: 2 };
    render(HomePage);
    await screen.findByText("2 overdue");
    expect(screen.getByText("3 due in the next two months.")).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: "See what is coming up" })
        .getAttribute("href"),
    ).toBe("/due");
  });

  it("mentions the shopping list only when there is something to buy", async () => {
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/catalogue?limit=8")
        return {
          results: [
            {
              id: "record-1",
              title: "Tape",
              kind: { key: "item", display_name: "Item" },
              record_state: "ready",
              representative_media_id: null,
            },
          ],
        };
      if (path.startsWith("/catalogue/stock?")) return { total_to_buy: 1 };
      return base(path);
    });
    render(HomePage);
    await screen.findByText("1 thing to buy");
    expect(
      screen
        .getByRole("link", { name: "Open the shopping list" })
        .getAttribute("href"),
    ).toBe("/shopping");
  });

  it("shows a retryable failure instead of a false empty catalogue, then recovers", async () => {
    apiMock.mockRejectedValueOnce(new Error("Network unavailable"));
    render(HomePage);
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Could not load your catalogue. Try again.",
    );
    expect(screen.queryByText("Your catalogue is empty")).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Your catalogue is empty")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(apiMock).toHaveBeenCalledTimes(10);
  });

  it("consumes a rejected read after the route unmounts", async () => {
    let reject!: (error: Error) => void;
    apiMock.mockImplementationOnce(
      () =>
        new Promise((_resolve, fail) => {
          reject = fail;
        }),
    );
    const { unmount } = render(HomePage);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(5));
    unmount();
    reject(new Error("Obsolete failure"));
    await tick();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("counts runs parked for an outside agent instead of saying nothing waits", async () => {
    summary = {
      active: 2,
      waiting_external: 14,
      oldest_waiting_external_at: thisYearFirstOfDecember,
      failed: 0,
      waiting_external_profiles: [
        {
          profile_name: "Passive processing",
          count: 14,
          oldest_at: thisYearFirstOfDecember,
        },
      ],
    };
    render(HomePage);
    expect(
      await screen.findByText("Waiting for an outside agent"),
    ).toBeTruthy();
    expect(
      screen.getByText(/14 runs since 1 Dec, from “Passive processing”/),
    ).toBeTruthy();
    expect(screen.getByText("Working in the background")).toBeTruthy();
    expect(screen.queryByText("Nothing running")).toBeNull();
    expect(
      screen
        .getByRole("link", { name: /See the waiting runs/ })
        .getAttribute("href"),
    ).toBe("/activity?state=waiting_external");
  });
});
