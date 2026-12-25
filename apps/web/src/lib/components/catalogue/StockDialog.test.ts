// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import StockDialog from "./StockDialog.svelte";
import { ApiError } from "$lib/api/client";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", async (original) => ({
  ...(await original<typeof import("$lib/api/client")>()),
  api: apiMock,
}));

const record = { id: "tape", title: "Tape", version: 7 };
const open = (
  stock: {
    quantity: number | null;
    minimum: number | null;
    toBuy: number | null;
  } = { quantity: null, minimum: null, toBuy: null },
) => {
  const events = { onclose: vi.fn(), onsaved: vi.fn(), onstale: vi.fn() };
  const { rerender } = render(StockDialog, { record, stock, ...events });
  return { ...events, rerender };
};
const type = (label: string, value: string) =>
  fireEvent.input(screen.getByLabelText(label), { target: { value } });
const save = () =>
  fireEvent.click(screen.getByRole("button", { name: "Save" }));

beforeEach(() => {
  apiMock.mockReset();
  apiMock.mockResolvedValue({ nodes: [], results: [] });
});
afterEach(() => cleanup());

describe("the stock of a record", () => {
  it("counts one thing nobody counted, and checks the version once", async () => {
    const { onsaved } = open();
    await type("Keep at least", "4");
    await save();
    await waitFor(() => expect(onsaved).toHaveBeenCalled());
    expect(apiMock.mock.calls[0]![1].json.commands).toEqual([
      {
        node: "tape",
        expected_version: 7,
        op: "set_property",
        key: "quantity",
        value: 1,
      },
      {
        node: "tape",
        op: "set_property",
        key: "minimum_quantity",
        value: 4,
      },
    ]);
  });

  it("sends only what changed, and clears what was emptied", async () => {
    const { onsaved } = open({ quantity: 2, minimum: 4, toBuy: 3 });
    await type("You have", "0");
    await type("To buy anyway", "");
    await save();
    await waitFor(() => expect(onsaved).toHaveBeenCalled());
    expect(
      apiMock.mock.calls[0]![1].json.commands.map(
        ({ op, key, value }: { op: string; key: string; value?: number }) => [
          op,
          key,
          value,
        ],
      ),
    ).toEqual([
      ["set_property", "quantity", 0],
      ["clear_property", "to_buy", undefined],
    ]);
  });

  it("saves nothing without a change", async () => {
    const { onclose } = open({ quantity: 2, minimum: 4, toBuy: null });
    await save();
    expect(onclose).toHaveBeenCalled();
    expect(apiMock).not.toHaveBeenCalled();
  });

  it("refuses part of a thing, and needs a count", async () => {
    open({ quantity: 2, minimum: 4, toBuy: null });
    await type("Keep at least", "1.5");
    expect(screen.getByRole("alert").textContent).toBe("Use whole numbers.");
    await type("Keep at least", "2");
    await type("You have", "");
    expect(screen.getByRole("alert").textContent).toMatch(/how many you have/);
    expect(
      (screen.getByRole("button", { name: "Save" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("goes by the numbers it opened with when the page reloads behind it", async () => {
    const { onsaved, rerender } = open({
      quantity: 5,
      minimum: null,
      toBuy: null,
    });
    await rerender({
      record: { ...record, version: 8 },
      stock: { quantity: 4, minimum: null, toBuy: null },
    });
    await type("Keep at least", "4");
    await save();
    await waitFor(() => expect(onsaved).toHaveBeenCalled());
    expect(apiMock.mock.calls[0]![1].json.commands).toEqual([
      {
        node: "tape",
        expected_version: 7,
        op: "set_property",
        key: "minimum_quantity",
        value: 4,
      },
    ]);
  });

  it("does not overwrite a newer count", async () => {
    apiMock.mockRejectedValue(new ApiError("Changed", 409, null));
    const { onstale } = open({ quantity: 2, minimum: 4, toBuy: null });
    await type("You have", "3");
    await save();
    await waitFor(() => expect(onstale).toHaveBeenCalled());
  });
});
