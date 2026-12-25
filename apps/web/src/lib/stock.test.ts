import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  buyCount,
  canStock,
  changeCount,
  isStocked,
  stockOf,
  stockText,
} from "./stock";
import { ApiError } from "$lib/api/client";
import type { ToastAction } from "$lib/stores/toasts";

const { commandsMock, notifyMock } = vi.hoisted(() => ({
  commandsMock: vi.fn(),
  notifyMock: vi.fn(),
}));
vi.mock("$lib/api/catalogueCommands", () => ({
  runCatalogueCommands: commandsMock,
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

const value = (key: string, content: unknown, review_state = "accepted") => ({
  key,
  value: content,
  review_state,
});
const stock = (
  quantity: number | null,
  minimum: number | null,
  toBuy: number | null = null,
) => ({ quantity, minimum, toBuy });
const inUse = ["quantity", "minimum_quantity", "to_buy"].map((key) => ({
  key,
  value_type: "number",
  applicable_kind_keys: ["item"],
  retired_at: null as string | null,
}));
const tape = { id: "tape", title: "Tape", version: 7, toBuy: null };
const answer = (changed = true, version = 8) => ({
  results: [{ changed }],
  nodes: [{ id: "tape", version, previous_version: 7 }],
});
const undo = () =>
  (notifyMock.mock.calls.at(-1)![3] as ToastAction | undefined)!;
const operationId = (call: number) =>
  commandsMock.mock.calls[call]![1].operationId as string;

beforeEach(() => {
  commandsMock.mockReset();
  notifyMock.mockReset();
});

describe("reading the stock", () => {
  it("takes confirmed numbers only", () => {
    expect(
      stockOf(
        [
          value("quantity", 2),
          value("minimum_quantity", 4, "edited"),
          value("to_buy", 9, "proposed"),
        ],
        inUse,
      ),
    ).toEqual(stock(2, 4));
    const own = stockOf([value("to_buy", "the blue one")], inUse);
    expect(own).toEqual(stock(null, null));
    expect(isStocked(own)).toBe(false);
    const retired = inUse.map((item) =>
      item.key === "minimum_quantity"
        ? { ...item, retired_at: "2026-01-01" }
        : item,
    );
    expect(
      stockOf([value("quantity", 2), value("minimum_quantity", 4)], retired),
    ).toEqual(stock(2, null));
  });

  it("buys up to the minimum, or what was asked for if that is more", () => {
    expect(buyCount(stock(2, 4))).toBe(2);
    expect(buyCount(stock(4, 4))).toBe(0);
    expect(buyCount(stock(9, 4))).toBe(0);
    expect(buyCount(stock(9, 4, 3))).toBe(3);
    expect(buyCount(stock(1, 4, 2))).toBe(3);
    // Nobody counted it, so there is one.
    expect(buyCount(stock(null, 2))).toBe(1);
    // A count of its own asks for nothing.
    expect(buyCount(stock(0, null))).toBe(0);
  });

  it("says what is left", () => {
    expect(stockText(stock(2, 4))).toBe("2 left, keep at least 4");
    expect(stockText(stock(0, 1))).toBe("None left, keep at least 1");
    expect(stockText(stock(null, null, 3))).toBe("1 left");
  });

  it("is offered where the property is in use", () => {
    const minimum = {
      key: "minimum_quantity",
      value_type: "number",
      applicable_kind_keys: ["item"],
      retired_at: null,
    };
    expect(canStock([minimum], "item")).toBe(true);
    expect(canStock([minimum], "book")).toBe(false);
    expect(canStock([{ ...minimum, value_type: "text" }], "item")).toBe(false);
    expect(canStock([{ ...minimum, retired_at: "2026-01-01" }], "item")).toBe(
      false,
    );
  });
});

describe("changing the count", () => {
  it("sends how many were used and takes that back", async () => {
    commandsMock.mockResolvedValue(answer());
    const onchange = vi.fn();
    expect(await changeCount({ ...tape, toBuy: 3 }, -1, onchange)).toBe(true);
    expect(commandsMock.mock.calls[0]![0]).toEqual([
      { op: "change_quantity", node: "tape", by: -1 },
    ]);
    expect(notifyMock.mock.calls[0]![0]).toBe("Used one of “Tape”.");
    expect(onchange).toHaveBeenCalledTimes(1);

    undo().run();
    await vi.waitFor(() => expect(onchange).toHaveBeenCalledTimes(2));
    // Putting one back would count towards what is still to buy.
    expect(commandsMock.mock.calls[1]![0]).toEqual([
      { op: "change_quantity", node: "tape", by: 1, expected_version: 8 },
      { op: "set_property", node: "tape", key: "to_buy", value: 3 },
    ]);
  });

  it("offers no way back once somebody else changed the record", async () => {
    commandsMock.mockResolvedValue(answer());
    await changeCount({ ...tape, version: 5, toBuy: 3 }, -1, vi.fn());
    expect(notifyMock.mock.calls[0]![0]).toBe("Used one of “Tape”.");
    expect(undo()).toBeUndefined();
  });

  it("offers nothing to take back when there was none left", async () => {
    commandsMock.mockResolvedValue(answer(false));
    expect(await changeCount(tape, -1, vi.fn())).toBe(true);
    expect(notifyMock.mock.calls[0]).toEqual([
      "There is none left to use.",
      "neutral",
    ]);
  });

  it("counts a change once when its answer got lost", async () => {
    commandsMock.mockRejectedValueOnce(new ApiError("No connection", 0, null));
    commandsMock.mockResolvedValue(answer());
    expect(await changeCount(tape, 2, vi.fn())).toBe(false);
    await changeCount(tape, 2, vi.fn());
    expect(operationId(1)).toBe(operationId(0));
    await changeCount(tape, 2, vi.fn());
    expect(operationId(2)).not.toBe(operationId(1));
  });

  it("counts a new change after the lost one turned out to have arrived", async () => {
    commandsMock.mockRejectedValueOnce(new ApiError("No connection", 0, null));
    commandsMock.mockResolvedValue(answer());
    await changeCount(tape, -1, vi.fn());
    await changeCount({ ...tape, version: 8 }, -1, vi.fn());
    expect(operationId(1)).not.toBe(operationId(0));
  });
});
