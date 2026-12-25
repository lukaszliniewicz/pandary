// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { writable } from "svelte/store";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { FailedCapture } from "$lib/offline/captureQueue";

const { confirmMock, discardMock, notifyMock, retryMock } = vi.hoisted(() => ({
  confirmMock: vi.fn(),
  discardMock: vi.fn(),
  notifyMock: vi.fn(),
  retryMock: vi.fn(),
}));
const state = writable({
  queued: 0,
  failed: 0,
  failures: [] as FailedCapture[],
  draining: false,
  lastError: null as string | null,
});
vi.mock("$lib/confirm.svelte", () => ({ confirmAction: confirmMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/offline/captureQueue", () => ({
  // Read late: the mock is built before the store above exists.
  captureQueueState: {
    subscribe: (...args: Parameters<typeof state.subscribe>) =>
      state.subscribe(...args),
  },
  discardFailedCapture: discardMock,
  retryCaptureQueue: retryMock,
}));

import FailedCaptures from "./FailedCaptures.svelte";

function failure(overrides: Partial<FailedCapture> = {}): FailedCapture {
  return {
    id: "one",
    provisionalName: "Desk lamp",
    note: null,
    createdAt: "2026-12-22T10:00:00Z",
    lastError: "The destination no longer exists.",
    attempts: 1,
    fileCount: 2,
    firstImage: null,
    acceptedNodeId: null,
    ...overrides,
  };
}

function show(...failures: FailedCapture[]): void {
  state.set({
    queued: failures.length,
    failed: failures.length,
    failures,
    draining: false,
    lastError: null,
  });
  render(FailedCaptures);
}

beforeEach(() => {
  vi.clearAllMocks();
  discardMock.mockResolvedValue("discarded");
});
afterEach(cleanup);

describe("refused captures", () => {
  it("shows nothing while no capture was refused", () => {
    show();
    expect(document.querySelector("section")).toBeNull();
  });

  it("names each refused capture and says why", () => {
    show(
      failure(),
      failure({
        id: "two",
        provisionalName: null,
        note: "Blue toolbox\nsecond line",
        lastError: null,
      }),
    );
    expect(
      screen.getByRole("heading", { name: "2 captures could not be sent" }),
    ).toBeTruthy();
    expect(screen.getByText("The destination no longer exists.")).toBeTruthy();
    expect(screen.getByText("Blue toolbox")).toBeTruthy();
  });

  it("discards only after the reader confirms", async () => {
    show(failure());
    const discard = screen.getByRole("button", { name: "Discard Desk lamp" });

    confirmMock.mockResolvedValueOnce(false);
    await fireEvent.click(discard);
    expect(discardMock).not.toHaveBeenCalled();

    confirmMock.mockResolvedValueOnce(true);
    await fireEvent.click(discard);
    await vi.waitFor(() => expect(discardMock).toHaveBeenCalledWith("one"));
    expect(confirmMock.mock.calls[1]?.[0]).toMatchObject({
      body: "Its 2 files exist only in this browser and will be deleted.",
      tone: "danger",
    });
  });

  it("does not claim that a half-sent capture exists only here", async () => {
    show(failure({ acceptedNodeId: "node-1" }));
    expect(
      screen.getByRole("link", { name: "Open record" }).getAttribute("href"),
    ).toBe("/catalogue/node-1");
    confirmMock.mockResolvedValue(false);
    await fireEvent.click(
      screen.getByRole("button", { name: "Discard Desk lamp" }),
    );
    expect(confirmMock.mock.calls[0]?.[0].body).toContain(
      "What was already sent is not affected.",
    );
  });

  it.each([
    [() => discardMock.mockResolvedValue("kept"), /so it was kept/],
    [() => discardMock.mockResolvedValue("gone"), /in another tab/],
    [
      () => discardMock.mockRejectedValue(new Error("Storage failed")),
      /Storage failed/,
    ],
  ])("says what happened when nothing was discarded", async (arrange, text) => {
    arrange();
    show(failure());
    confirmMock.mockResolvedValue(true);
    await fireEvent.click(
      screen.getByRole("button", { name: "Discard Desk lamp" }),
    );
    await vi.waitFor(() => expect(notifyMock.mock.calls[0]?.[0]).toMatch(text));
  });

  it("retries all of them together", async () => {
    show(failure());
    await fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retryMock).toHaveBeenCalledOnce();
  });
});
