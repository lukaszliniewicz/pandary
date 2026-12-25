import { beforeEach, describe, expect, it, vi } from "vitest";

import { byBorrower, canLend, loanOf, returnLoans, withoutLoan } from "./loans";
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
const drill = {
  id: "drill",
  title: "Drill",
  version: 7,
  lentTo: "Anna",
  lentOn: "2026-12-01",
  dueBack: null,
};
const undo = () =>
  (notifyMock.mock.calls.at(-1)![3] as ToastAction | undefined)!;

beforeEach(() => {
  commandsMock.mockReset();
  notifyMock.mockReset();
});

describe("reading a loan", () => {
  it("takes confirmed values only, and a return date on its own", () => {
    expect(
      loanOf([value("lent_to", " Anna "), value("lent_on", "2026-12-01")]),
    ).toEqual({ lentTo: "Anna", lentOn: "2026-12-01", dueBack: null });
    expect(loanOf([value("due_back", "2027-01-10")])).toEqual({
      lentTo: null,
      lentOn: null,
      dueBack: "2027-01-10",
    });
    expect(loanOf([value("lent_to", "Anna", "proposed")])).toBeNull();
    expect(loanOf([value("lent_on", "2026-12-01")])).toBeNull();
  });

  it("takes no date from a property that means something else", () => {
    expect(loanOf([value("due_back", "after the holidays")])).toBeNull();
  });

  it("keeps the loan out of property forms, but not a return date on its own", () => {
    const define = (key: string, value_type: string) => ({
      key,
      value_type,
      applicable_kind_keys: ["item"],
      retired_at: null,
    });
    const definitions = [
      define("lent_to", "text"),
      define("lent_on", "date"),
      define("due_back", "date"),
      define("colour", "text"),
    ];
    const keys = (lent: boolean) =>
      withoutLoan(definitions, ["item"], lent).map(({ key }) => key);
    expect(keys(false)).toEqual(["due_back", "colour"]);
    expect(keys(true)).toEqual(["colour"]);
    const own = [definitions[0]!, define("lent_on", "text")];
    expect(withoutLoan(own, ["item"], true).map(({ key }) => key)).toEqual([
      "lent_on",
    ]);
    // Without "Lent to" the others are properties like any other.
    expect(withoutLoan(definitions.slice(1), ["item"])).toHaveLength(3);
  });

  it("offers lending only where the property is in use for every kind", () => {
    const definition = {
      key: "lent_to",
      value_type: "text",
      applicable_kind_keys: ["item", "book"],
      retired_at: null as string | null,
    };
    expect(canLend([definition], ["item", "book"])).toBe(true);
    expect(canLend([definition], ["item", "room"])).toBe(false);
    expect(canLend([{ ...definition, retired_at: "2026" }], ["item"])).toBe(
      false,
    );
    expect(canLend([], ["item"])).toBe(false);
  });

  it("lists one person once, however the name was typed", () => {
    const items = ["Anna", "anna ", "Tom"].map((lent_to) => ({ lent_to }));
    expect(
      byBorrower(items).map(({ name, items }) => [name, items.length]),
    ).toEqual([
      ["Anna", 2],
      ["Tom", 1],
    ]);
  });
});

describe("getting things back", () => {
  it("ends the loan at the version it was read, and undoes it whole", async () => {
    commandsMock.mockResolvedValue({ nodes: [{ id: "drill", version: 9 }] });
    const onchange = vi.fn();
    await returnLoans([drill], onchange);
    expect(commandsMock).toHaveBeenLastCalledWith([
      { op: "return", node: "drill", expected_version: 7 },
    ]);
    expect(notifyMock.mock.calls[0]![0]).toBe("“Drill” is back.");
    expect(onchange).toHaveBeenCalledTimes(1);

    undo().run();
    await vi.waitFor(() => expect(onchange).toHaveBeenCalledTimes(2));
    expect(commandsMock).toHaveBeenLastCalledWith([
      {
        op: "lend",
        node: "drill",
        expected_version: 9,
        lent_to: "Anna",
        lent_on: "2026-12-01",
        due_back: null,
      },
    ]);
  });

  it("puts a lone return date back as one", async () => {
    commandsMock.mockResolvedValue({ nodes: [{ id: "drill", version: 8 }] });
    await returnLoans(
      [{ ...drill, lentTo: null, lentOn: null, dueBack: "2027-01-10" }],
      () => {},
    );
    undo().run();
    await vi.waitFor(() => expect(commandsMock).toHaveBeenCalledTimes(2));
    expect(commandsMock).toHaveBeenLastCalledWith([
      {
        op: "set_property",
        node: "drill",
        expected_version: 8,
        key: "due_back",
        value: "2027-01-10",
      },
    ]);
  });

  it("does not end a loan that was made since, and shows the new one", async () => {
    commandsMock.mockRejectedValue(new ApiError("version conflict", 409, null));
    const onchange = vi.fn();
    await returnLoans([drill], onchange);
    expect(notifyMock).toHaveBeenCalledTimes(1);
    expect(notifyMock.mock.calls[0]).toEqual([
      expect.stringContaining("nothing was saved"),
      "danger",
    ]);
    expect(onchange).toHaveBeenCalledTimes(1);
  });
});
