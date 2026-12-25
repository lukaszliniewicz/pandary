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
import type { ShareOptions } from "$lib/api/types";
import ShareDialog from "./ShareDialog.svelte";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", async (original) => ({
  ...(await original<typeof import("$lib/api/client")>()),
  api: apiMock,
}));

const { guard } = vi.hoisted(() => ({
  guard: { dirty: (): boolean => false },
}));
vi.mock("$lib/unsavedChanges", () => ({
  guardUnsavedChanges: (dirty: () => boolean) => (guard.dirty = dirty),
}));

const property = (key: string, text: string, suggested: boolean) => ({
  key,
  display_name: key,
  value_type: "text",
  text,
  suggested,
});
const options: ShareOptions = {
  title: "Cordless drill",
  kind: "Item",
  description: "With two batteries.",
  book: null,
  photos: [
    { id: "front", suggested: true },
    { id: "receipt", suggested: false },
  ],
  properties: [
    property("Brand", "Bosch", true),
    property("Purchase price", "249.99 PLN", false),
  ],
};
const url = `https://pandary.example/shared#${"A".repeat(43)}`;
const created = { url, link: { expires_at: "2027-01-10T12:00:00Z" } };
const box = (name: RegExp) =>
  screen.getByRole<HTMLInputElement>("checkbox", { name });
const sent = () =>
  apiMock.mock.calls
    .filter(([, request]) => request?.method === "POST")
    .map(([path, request]) => ({ path, ...request.json }));

beforeEach(() => {
  apiMock.mockReset();
  apiMock.mockImplementation(async (path: string) =>
    path.endsWith("/share-options") ? options : created,
  );
});
afterEach(() => cleanup());

describe("sharing a record", () => {
  it("ticks only what describes the thing", async () => {
    const onshared = vi.fn();
    render(ShareDialog, { recordId: "drill", onclose: vi.fn(), onshared });
    await screen.findByRole("heading", { name: "Share “Cordless drill”" });
    expect(box(/Photo 1/).checked).toBe(true);
    expect(box(/Photo 2/).checked).toBe(false);
    expect(box(/Description/).checked).toBe(true);
    expect(box(/Brand Bosch/).checked).toBe(true);
    expect(box(/Purchase price 249.99 PLN/).checked).toBe(false);
    await fireEvent.click(screen.getByRole("button", { name: "Make link" }));
    await waitFor(() => expect(onshared).toHaveBeenCalledOnce());
    expect(sent()).toEqual([
      {
        path: "/nodes/drill/share-links",
        description: true,
        book: false,
        photo_ids: ["front"],
        property_keys: ["Brand"],
        days: 7,
      },
    ]);
  });

  it("sends the choices as they were changed and gives the link to copy", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    render(ShareDialog, {
      recordId: "drill",
      onclose: vi.fn(),
      onshared: vi.fn(),
    });
    await fireEvent.click(
      await screen.findByRole("button", { name: "Tick all" }),
    );
    await fireEvent.click(box(/Description/));
    await fireEvent.click(box(/Purchase price/));
    await fireEvent.click(screen.getByRole("radio", { name: "1 day" }));
    await fireEvent.click(screen.getByRole("button", { name: "Make link" }));
    const link = await screen.findByLabelText<HTMLInputElement>("Link");
    expect(link.value).toBe(url);
    expect(sent()[0]).toMatchObject({
      description: false,
      photo_ids: ["front", "receipt"],
      property_keys: ["Brand", "Purchase price"],
      days: 1,
    });
    await fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    expect(writeText).toHaveBeenCalledWith(url);
    await screen.findByRole("button", { name: "Copied" });
    vi.unstubAllGlobals();
  });

  it("keeps a new link on screen until it was copied, and makes only one", async () => {
    const onclose = vi.fn();
    render(ShareDialog, { recordId: "drill", onclose, onshared: vi.fn() });
    await fireEvent.click(
      await screen.findByRole("button", { name: "Make link" }),
    );
    const link = await screen.findByLabelText<HTMLInputElement>("Link");
    await fireEvent.submit(link.form!);
    expect(sent()).toHaveLength(1);
    expect(guard.dirty()).toBe(true);
    await fireEvent.keyDown(link, { key: "Escape" });
    expect(onclose).not.toHaveBeenCalled();
    await fireEvent.copy(link);
    expect(guard.dirty()).toBe(false);
    await fireEvent.keyDown(link, { key: "Escape" });
    expect(onclose).toHaveBeenCalledOnce();
  });

  it("keeps the choices when the server refuses", async () => {
    const onshared = vi.fn();
    render(ShareDialog, { recordId: "drill", onclose: vi.fn(), onshared });
    await screen.findByRole("button", { name: "Make link" });
    apiMock.mockRejectedValue(
      new ApiError("This record changed in the meantime.", 409, null),
    );
    await fireEvent.click(box(/Purchase price/));
    await fireEvent.click(screen.getByRole("button", { name: "Make link" }));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "This record changed",
    );
    expect(box(/Purchase price/).checked).toBe(true);
    // The answer may have been lost after a link was made, so the record looks again.
    expect(onshared).toHaveBeenCalledOnce();
  });
});
