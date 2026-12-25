// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "$lib/api/client";
import type { CatalogueRequest, RequestRecord } from "$lib/api/types";
import RequestList from "./RequestList.svelte";

const { apiMock, notifyMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  notifyMock: vi.fn(),
}));
vi.mock("$app/paths", () => ({
  resolve: (route: string, values: { id?: string } = {}) =>
    route.replace("[id]", values.id ?? ""),
}));
vi.mock("$lib/api/client", async (original) => ({
  ...(await original<typeof import("$lib/api/client")>()),
  api: apiMock,
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

const record = (
  id: string,
  title: string | null,
  more: Partial<RequestRecord> = {},
): RequestRecord => ({
  id,
  title,
  code: null,
  photo_id: null,
  place: "Electronics 1",
  quantity: null,
  ...more,
});
const request = (more: Partial<CatalogueRequest> = {}): CatalogueRequest => ({
  id: "request-1",
  state: "ready",
  version: 2,
  created_at: "2026-12-24T09:00:00Z",
  asked_by: "Robin",
  record: record("sensor", null, { place: null }),
  photo_ids: ["photo-1"],
  recording_ids: [],
  words: "An ESP32, a DHT and a pressure sensor.",
  arriving: false,
  feedback: null,
  plan: {
    summary: "Your temperature sensor, made of two boards.",
    name: "Temperature sensor",
    place: "Living room",
    parts: [
      {
        said: "ESP32",
        sure: true,
        count: 1,
        record: record("esp", "ESP32 board", { quantity: 8 }),
        others: [],
      },
      {
        said: "pressure sensor",
        sure: false,
        count: 1,
        record: record("bmp180", "BMP180"),
        others: [record("bmp280", "BMP280"), record("bme", "BME680")],
      },
    ],
    also: [
      {
        record: record("nozzle", "Old nozzle"),
        what: "Archived the record as worn out",
      },
    ],
    prepared_by: "Claude",
    prepared_at: "2026-12-24T09:05:00Z",
  },
  answered_at: null,
  can_undo: false,
  ...more,
});

/** The server's list, which an answer changes. */
let items: CatalogueRequest[];
const sent = (): unknown[][] =>
  apiMock.mock.calls
    .filter(([, options]) => options?.method)
    .map(([path, options]) => [path, options.method, options.json]);

beforeEach(() => {
  items = [request()];
  apiMock.mockImplementation((path: string, options?: { method?: string }) => {
    if (!options?.method) return Promise.resolve({ items });
    const done = request({ state: "done", version: 3, can_undo: true });
    items = [];
    return Promise.resolve(path.endsWith("/do") ? done : request());
  });
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe("a plan", () => {
  it("asks only about the part that is unsure, and shows other changes", async () => {
    render(RequestList);
    await screen.findByRole("heading", { name: /made of two boards/ });
    expect(screen.getByText("Is this the pressure sensor?")).toBeTruthy();
    expect(screen.queryByText("Is this the ESP32?")).toBeNull();
    expect(
      screen.getByText(/Archived the record as worn out/).textContent,
    ).toMatch(/Old nozzle:\s+Archived/);
    // The chosen records are in sight, so that a wrong one is noticed.
    expect(screen.getByRole("link", { name: "ESP32 board" })).toBeTruthy();
    expect(screen.getByText("1 of 8, from Electronics 1")).toBeTruthy();
    expect(
      screen.getByText("“Temperature sensor” in Living room"),
    ).toBeTruthy();
  });

  it("sends the picture somebody chose, and offers to take it back", async () => {
    const onanswer = vi.fn();
    render(RequestList, { onanswer });
    const another = await screen.findByRole("button", {
      name: "Another one for the pressure sensor",
    });
    await fireEvent.click(another);
    expect(screen.getByRole("link", { name: "BMP280" })).toBeTruthy();
    await fireEvent.click(another);
    await fireEvent.click(another);
    // Round to the first one again, and on to the second.
    expect(screen.getByRole("link", { name: "BMP180" })).toBeTruthy();
    await fireEvent.click(another);
    await fireEvent.click(screen.getByRole("button", { name: "Do it" }));

    await waitFor(() => expect(onanswer).toHaveBeenCalled());
    expect(sent()).toEqual([
      [
        "/requests/request-1/do",
        "POST",
        { expected_version: 2, picks: { 1: "bmp280" } },
      ],
    ]);
    await waitFor(() => expect(screen.queryByRole("article")).toBeNull());
    const undo = notifyMock.mock.calls[0]![3];
    expect(undo.label).toBe("Undo");
    undo.run();
    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent()[1]).toEqual([
      "/requests/request-1/undo",
      "POST",
      { expected_version: 3 },
    ]);
  });

  it("goes back with a few words", async () => {
    render(RequestList);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Not like this" }),
    );
    const back = screen.getByRole<HTMLButtonElement>("button", {
      name: "Send back",
    });
    expect(back.disabled).toBe(true);
    const words = screen.getByLabelText("What should be different?");
    await waitFor(() => expect(document.activeElement).toBe(words));
    await fireEvent.input(words, { target: { value: "The smaller one." } });
    await fireEvent.click(back);
    expect(sent()).toEqual([
      [
        "/requests/request-1/return",
        "POST",
        { expected_version: 2, words: "The smaller one." },
      ],
    ]);
  });

  it("says that nothing was done when the catalogue went on", async () => {
    render(RequestList);
    const run = await screen.findByRole("button", { name: "Do it" });
    items = [
      request({ state: "waiting", version: 3, plan: null, feedback: "Old." }),
    ];
    apiMock.mockRejectedValueOnce(
      new ApiError("Version", 409, {
        detail: { code: "request_plan_outdated", message: "Version" },
      }),
    );
    await fireEvent.click(run);
    await screen.findByText("1 request waits for your assistant");
    expect(notifyMock.mock.calls[0]![0]).toContain("nothing was done");
  });
});

describe("the list", () => {
  it("shows nothing at all without a request", async () => {
    items = [];
    const { container } = render(RequestList);
    await waitFor(() => expect(apiMock).toHaveBeenCalled());
    expect(container.textContent?.trim()).toBe("");
  });

  it("keeps the last one on its record, with a way back", async () => {
    items = [request({ state: "done", version: 3, can_undo: true })];
    render(RequestList, { record: { id: "sensor", version: 5 } });
    await fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
    expect(apiMock.mock.calls[0]![0]).toBe("/requests?node_id=sensor");
    expect(sent()[0]).toEqual([
      "/requests/request-1/undo",
      "POST",
      { expected_version: 3 },
    ]);
  });

  it("folds what waits for the assistant, and lets it go", async () => {
    items = [
      request({ state: "waiting", plan: null, words: "", arriving: true }),
    ];
    render(RequestList);
    await screen.findByText("Still arriving");
    await fireEvent.click(screen.getByText(/1 request waits/));
    await fireEvent.click(screen.getByRole("button", { name: "Drop" }));
    expect(sent()).toEqual([
      ["/requests/request-1?expected_version=2", "DELETE", undefined],
    ]);
  });
});
