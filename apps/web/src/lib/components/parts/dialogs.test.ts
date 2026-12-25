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
import type { PickedRecord } from "$lib/parts";
import BuildDialog from "./BuildDialog.svelte";
import LeftAsDialog from "./LeftAsDialog.svelte";
import PickRecordDialog from "./PickRecordDialog.svelte";
import TakeDialog from "./TakeDialog.svelte";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", async (original) => ({
  ...(await original<typeof import("$lib/api/client")>()),
  api: apiMock,
}));

const found = (id: string, title: string, quantity?: number) => ({
  id,
  title,
  parent_id: "box",
  kind: { key: "item", display_name: "Item" },
  representative_media_id: null,
  breadcrumb: [
    { id: "box", name: "Electronics 1", kind_key: "box", code: null },
    { id, name: title, kind_key: "item", code: null },
  ],
  quantity: quantity ?? null,
  attributes: {},
});
const things = [found("esp", "ESP32", 8), found("dht", "DHT22")];
const click = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const sent = () => apiMock.mock.lastCall![1].json;

beforeEach(() => {
  apiMock.mockReset();
  apiMock.mockImplementation(async (path: string) =>
    path.startsWith("/catalogue?")
      ? { results: things }
      : { nodes: [], results: [{ node_id: "new" }] },
  );
});
afterEach(() => cleanup());

describe("choosing a record", () => {
  const open = (values: Record<string, unknown> = {}) => {
    const onpick = vi.fn<(records: PickedRecord[]) => Promise<string | null>>();
    onpick.mockResolvedValue(null);
    render(PickRecordDialog, {
      title: "Parts",
      action: (count: number) => `Add ${count}`,
      onclose: vi.fn(),
      onpick,
      ...values,
    });
    return onpick;
  };

  it("keeps a choice through another search, and leaves the thing itself out", async () => {
    const onpick = open({ several: true, takesFromLots: true, exclude: ["x"] });
    await screen.findByText("You have 8. One is taken from them.");
    await click(/ESP32/);
    apiMock.mockResolvedValue({ results: [found("x", "Sensor"), things[1]] });
    const search = screen.getByRole("searchbox");
    await fireEvent.input(search, { target: { value: "dht" } });
    await fireEvent.keyDown(search, { key: "Enter" });
    await waitFor(() => expect(apiMock.mock.lastCall![0]).toContain("q=dht"));
    expect(onpick).not.toHaveBeenCalled();
    expect(screen.queryByText("Sensor")).toBeNull();
    await click(/DHT22/);
    await click("Add 2");
    expect(
      onpick.mock.calls[0]![0].map(({ id, quantity }) => [id, quantity]),
    ).toEqual([
      ["esp", 8],
      ["dht", 1],
    ]);
  });

  it("replaces a single choice, and says why it did not work", async () => {
    const onpick = open();
    onpick.mockResolvedValue("A record can't be moved inside itself.");
    await screen.findByText("DHT22");
    await click(/ESP32/);
    await click(/DHT22/);
    await click("Add 1");
    expect(onpick.mock.calls[0]![0].map(({ id }) => id)).toEqual(["dht"]);
    expect((await screen.findByRole("alert")).textContent).toContain(
      "inside itself",
    );
  });
});

describe("making something", () => {
  const parts: PickedRecord[] = [
    ["esp", "ESP32", 8] as const,
    ["dht", "DHT22", 1] as const,
  ].map(([id, title, quantity]) => ({
    id,
    title,
    kindKey: "item",
    code: null,
    photoId: null,
    place: "Electronics 1",
    parentId: "box",
    isPart: false,
    quantity,
  }));
  const open = () => {
    const onbuilt = vi.fn();
    render(BuildDialog, {
      parts,
      places: [],
      onclose: vi.fn(),
      onbuilt,
    });
    return onbuilt;
  };
  const name = (value: string) =>
    fireEvent.input(screen.getByLabelText("What is it now?"), {
      target: { value },
    });

  it("creates the thing and fits its parts in one step", async () => {
    const onbuilt = open();
    await name("  Sensor ");
    await click("Make it");
    await waitFor(() => expect(onbuilt).toHaveBeenCalledWith("new", "Sensor"));
    expect(sent().commands).toEqual([
      {
        op: "create",
        ref: "whole",
        name: "Sensor",
        kind: "item",
        parent: null,
      },
      {
        op: "take",
        count: 1,
        node: "esp",
        to: "ref:whole",
        as_part: true,
      },
      { op: "move", node: "dht", to: "ref:whole", as_part: true },
    ]);
  });

  it("names the part that stopped it, and counts a repeated press once", async () => {
    open();
    await name("Sensor");
    apiMock.mockRejectedValue(
      new ApiError("Command 2 (move) failed: it is archived", 422, {}),
    );
    await click("Make it");
    expect((await screen.findByRole("alert")).textContent).toContain("“DHT22”");
    const first = sent().operation_id;
    await click("Make it");
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(2));
    expect(sent().operation_id).toBe(first);
  });
});

it("takes some of a lot, but never all of it", async () => {
  const ontaken = vi.fn();
  render(TakeDialog, {
    lot: { id: "esp", title: "ESP32", version: 4, quantity: 8 },
    parentId: null,
    places: [],
    onclose: vi.fn(),
    ontaken,
  });
  const count = screen.getByLabelText("How many of the 8");
  await fireEvent.input(count, { target: { value: "8" } });
  expect(
    (screen.getByRole("button", { name: "Take out" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  await fireEvent.input(count, { target: { value: "2" } });
  await click("Take out");
  await waitFor(() => expect(ontaken).toHaveBeenCalledWith("new"));
  expect(sent().commands).toEqual([
    { op: "take", node: "esp", count: 2, to: null, expected_version: 4 },
  ]);
});

it("asks what happened to a thing, and needs no answer", async () => {
  const onarchive = vi.fn();
  const ontakeapart = vi.fn();
  render(LeftAsDialog, {
    title: "Printer",
    partCount: 2,
    busy: false,
    problem: "",
    onclose: vi.fn(),
    onarchive,
    ontakeapart,
  });
  await click("Archive");
  expect(onarchive).toHaveBeenLastCalledWith(null);
  await fireEvent.click(screen.getByLabelText("Worn out"));
  await click("Archive");
  expect(onarchive).toHaveBeenLastCalledWith("worn_out");
  expect(screen.getByText(/Its 2 parts go with it/)).toBeTruthy();
  await click("Take it apart instead");
  expect(ontakeapart).toHaveBeenCalled();
});
